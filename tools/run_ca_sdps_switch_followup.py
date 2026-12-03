"""Run the single-AP RF recovery experiment or the capacity guard ablation."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from time import monotonic

from ca_sdps_design import (CA_NO_CAPACITY, CA_SDPS, FORMAL_SEEDS, MAIN_POLICIES, STATIC_POLICIES,
                            WINDOW_US, RfStage, Scenario, static_rf)
from ca_sdps_run import (PAIRED_COLUMNS, SEED_COLUMNS, SUMMARY_COLUMNS, compile_trace_runner, evaluate_batch,
                         mean_ci95, summarize_and_pair)
from pon_experiment_io import ROOT, create_experiment_directory, require, write_csv


RF_CHANGE_US = 150_000
RF_RETURN_US = 350_000
PLOT_STEP_NS = 25_000_000
CAPACITY_POLICIES = (CA_SDPS, CA_NO_CAPACITY)


def build_tasks(experiment):
    if experiment == "recovery":
        base = Scenario("single-ap-recovery", "recovery-38", 38, rf="secondary-per",
                        duty=100, intensity="hidden-strong", traffic_key="ca-mixed-38", collect_timeline=True)
        early = RfStage(0, RF_CHANGE_US, "secondary-per", 100, "hidden-strong")
        late = replace(early, start_us=RF_RETURN_US, end_us=WINDOW_US)
        yield replace(base, rf_stages=(early, late)), (
            ("hidden-first", 0, RF_CHANGE_US, "LCM"),
            ("clear", RF_CHANGE_US, RF_RETURN_US, "HCM"),
            ("hidden-again", RF_RETURN_US, WINDOW_US, "LCM"),
        )
        yield replace(base, name="anchor-clear-38", rf="clear", duty=0, policies=STATIC_POLICIES), (
            ("clear", 0, WINDOW_US, "HCM"),
        )
        yield replace(base, name="anchor-hidden-38", policies=STATIC_POLICIES,
                      rf_stages=static_rf("secondary-per", 100, "hidden-strong")), (
            ("hidden", 0, WINDOW_US, "LCM"),
        )
    else:
        base = Scenario("capacity-guard", "capacity-clear-60", 60, rf="secondary-per",
                        duty=100, intensity="hidden-strong", traffic_key="ca-mixed-60",
                        policies=CAPACITY_POLICIES, collect_timeline=True)
        yield replace(base, rf_stages=(RfStage(0, RF_CHANGE_US, "secondary-per", 100, "hidden-strong"),)), (
            ("hidden-overload", 0, RF_CHANGE_US, ""), ("clear", RF_CHANGE_US, WINDOW_US, "HCM"),
        )
        yield replace(base, name="capacity-mixed-60", rf="mixed", duty=65,
                      rf_stages=(RfStage(0, RF_CHANGE_US, "secondary-per", 100, "hidden-strong"),
                                 RfStage(RF_CHANGE_US, WINDOW_US, "primary", 65, "strong"),
                                 RfStage(RF_CHANGE_US, WINDOW_US, "secondary-per", 100, "hidden-mod"))), (
            ("hidden-overload", 0, RF_CHANGE_US, ""), ("mixed-cca-per", RF_CHANGE_US, WINDOW_US, "HCM"),
        )


def interval_metrics(part):
    duration = part[-1]["end_ns"] - part[0]["start_ns"]
    packets = sum(r["generated_packets"] for r in part)
    delivered = sum(r["cohort_delivered_packets"] for r in part)
    return dict(offered_mbps=sum(r["offered_bits"] for r in part) * 1_000 / duration,
                goodput_mbps=sum(r["delivered_bits"] for r in part) * 1_000 / duration,
                mean_delay_ms=sum(r["cohort_delay_ns"] for r in part) / delivered / 1e6 if delivered else None,
                final_success_pct=100 * delivered / packets if packets else None,
                hcm_pct=100 * sum(r["hcm_ns"] for r in part) / duration,
                ap_queue_peak_packets=max(r["ap_queue_packets_end"] for r in part),
                ap_queue_packets_end=part[-1]["ap_queue_packets_end"],
                e2e_backlog_packets_end=part[-1]["e2e_backlog_packets_end"])


def stage_rows(run, phases):
    identity = {key: run[key] for key in ("scenario", "seed", "policy")}
    bins = run["_timeline_rows"]
    decisions = run["_decision_rows"]
    switches = run["_switch_rows"]
    for phase, lo_us, hi_us, target in phases:
        lo, hi = lo_us * 1_000, hi_us * 1_000
        part = [r for r in bins if lo <= r["start_ns"] and r["end_ns"] <= hi]
        require(part and part[0]["start_ns"] == lo and part[-1]["end_ns"] == hi, f"Unaligned phase {phase}")
        start_mode = run["_initial_mode"] if lo == 0 else next(r["mode_end"] for r in bins if r["end_ns"] == lo)
        moves = [s for s in switches if lo <= s["end_ns"] < hi]
        hit = next((s["end_ns"] for s in moves if s["to_mode"] == target), None)
        response_ms = 0.0 if target and start_mode == target else (hit - lo) / 1e6 if hit is not None else None
        response = ("no-target" if not target else "already" if start_mode == target else
                    "switched" if hit is not None else "unreached")
        yield dict(identity, phase=phase, start_us=lo_us, end_us=hi_us,
                   start_mode=start_mode, end_mode=part[-1]["mode_end"], target_mode=target,
                   target_status=response, target_response_ms=response_ms,
                   switches_completed=len(moves),
                   capacity_decisions=sum(r.get("reason") == "CAPACITY_RECOVERY" and lo <= int(r["t_ns"]) < hi
                                          for r in decisions), **interval_metrics(part))


def plot_time_rows(run):
    bins = run["_timeline_rows"]
    period_ns = bins[0]["end_ns"] - bins[0]["start_ns"]
    require(PLOT_STEP_NS % period_ns == 0 and bins[-1]["end_ns"] % PLOT_STEP_NS == 0, "Unaligned plot grid")
    step = PLOT_STEP_NS // period_ns
    for start in range(0, len(bins), step):
        part = bins[start:start + step]
        yield dict(scenario=run["scenario"], policy=run["policy"], end_ms=part[-1]["end_ns"] / 1e6,
                   **interval_metrics(part))


def summarize(rows, keys, metrics):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in keys)].append(row)
    result = []
    for group_key, group in groups.items():
        record = dict(zip(keys, group_key), n_seeds=len(group))
        for name in metrics:
            values = [r[name] for r in group if r[name] is not None]
            avg, half = mean_ci95(values) if values else (None, None)
            record[f"{name}_mean"] = avg
            record[f"{name}_ci95_halfwidth"] = half
        if "target_status" in group[0]:
            for status in ("already", "switched", "unreached"):
                record[f"target_{status}_seeds"] = sum(r["target_status"] == status for r in group)
        result.append(record)
    return result


def write_rows(path, rows):
    columns = tuple(dict.fromkeys(key for row in rows for key in row))
    if columns:
        write_csv(path, columns, rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", choices=("recovery", "capacity"), required=True)
    parser.add_argument("--jar", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("--output must be a new result directory")
    jar, work = args.jar.resolve(), args.work.resolve()
    command = compile_trace_runner(jar, work, observations=True)
    tasks = list(build_tasks(args.experiment))
    groups = [([(scene, seed, p) for p in scene.policies], command, work)
              for scene, _ in tasks for seed in FORMAL_SEEDS]
    results = []
    started = monotonic()
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for batch in pool.map(evaluate_batch, groups):
            results.extend(batch)
            print(f"Completed {len(results)} simulations", flush=True)

    summary, paired = summarize_and_pair(results)
    if args.experiment == "recovery":
        require(set(tasks[0][0].policies) == set(MAIN_POLICIES), "Missing recovery baseline")
        for seed in FORMAL_SEEDS:
            require(len({r["input_sha256"] for r in results if r["seed"] == seed}) == 1,
                    f"Recovery and static references have unmatched traffic at seed {seed}")
    phase_map = {scene.name: phases for scene, phases in tasks}
    phase_seeds = [r for run in results for r in stage_rows(run, phase_map[run["scenario"]])]
    sample_rows = [r for run in results for r in plot_time_rows(run)]
    metrics = tuple(interval_metrics(results[0]["_timeline_rows"]))
    phase_summary = summarize(phase_seeds, ("scenario", "policy", "phase"),
                              (*metrics, "target_response_ms", "switches_completed", "capacity_decisions"))
    timeline_summary = summarize(sample_rows, ("scenario", "policy", "end_ms"), metrics)

    output = create_experiment_directory(ROOT / "results", args.output)
    csv_dir = output / "csv"
    csv_dir.mkdir()
    write_csv(csv_dir / "run-seeds.csv", SEED_COLUMNS, [{k: r[k] for k in SEED_COLUMNS} for r in results])
    write_csv(csv_dir / "run-summary.csv", SUMMARY_COLUMNS, summary)
    write_csv(csv_dir / "run-paired.csv", PAIRED_COLUMNS, paired)
    write_rows(csv_dir / "phase-seeds.csv", phase_seeds)
    write_rows(csv_dir / "phase-summary.csv", phase_summary)
    write_rows(csv_dir / "timeline-25ms-summary.csv", timeline_summary)
    for field, name in (("_timeline_rows", "timeline-5ms-seeds"), ("_switch_rows", "switch-events"),
                        ("_decision_rows", "decision-events")):
        write_rows(csv_dir / f"{name}.csv", [row for run in results for row in run[field]])

    files = ("tools/run_ca_sdps_switch_followup.py", "tools/ca_sdps_run.py", "tools/ca_sdps_design.py",
             "tools/ca_sdps_timeline.py", "tools/java/CaTrace.java")
    manifest = dict(experiment=args.experiment, runs=len(results), seeds=list(FORMAL_SEEDS),
                    scenarios=[dict(asdict(scene), phases=phases) for scene, phases in tasks],
                    stage_delay="per-arrival cohort; successful packets including deliveries after phase/window",
                    stage_goodput="successful deliveries timestamped in half-open interval, independent of arrival phase",
                    queue="AP waiting DL MPDUs at control ticks; zero after an audited empty natural end",
                    energy="AP radio and scan energy through common MAC settlement end per same scenario/seed",
                    jar_sha256=sha256(jar.read_bytes()).hexdigest(),
                    source_sha256={file: sha256((ROOT / file).read_bytes()).hexdigest() for file in files},
                    wall_seconds=round(monotonic() - started, 2))
    (csv_dir / "experiment-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(results)} simulations: {output}", flush=True)


if __name__ == "__main__":
    main()
