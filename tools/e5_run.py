"""Replay and audit E5 in the Java simulator. Outputs are derived from actual protocol events."""

from __future__ import annotations

import argparse
import os
import subprocess
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from statistics import mean
from time import monotonic

from e2_analyze import save
from e2_design import PILOT_SEEDS as E2_PILOT, SEEDS as E2_SEEDS
from e2_metrics import NETWORK, summarize_run
from e3_diagnose import replace_once
from e3_experiments import ACCEPTANCE_SEEDS as E3_SEEDS, DEVELOPMENT_SEEDS as E3_DEVELOPMENT
from e4_design import CALIBRATION_SEEDS as E4_DEVELOPMENT, FORMAL_SEEDS as E4_SEEDS
from e4_run import control_metrics, read_rows
from e5_design import DEVELOPMENT_SEEDS, E3, FIXED, FORMAL_SEEDS, HYST, STATIC, formal, packet_fixture, training
from e5_design import policy_overrides, scenario_settings
from pon_experiment_io import ROOT, require
from verify_c1_ap_observation import time_ns, write_properties
from verify_c2b1_sinr_per import parse_trace
from verify_c_phase import events
from verify_d1_mode_control import JAR

WORK = ROOT / "target/e5-interference"
OUT = ROOT / "results/e5-interference"
FROZEN_TUNING = ROOT / "tools/fixtures/e5-threshold-calibration.csv"
VOLUME_TOLERANCE = 0.01
PRIORITY_MARGIN_PP = 1.0


def compile_runner(*, detail=False):
    classes = WORK / ("power-check" if detail else "projection")
    classes.mkdir(parents=True, exist_ok=True)
    source = ROOT / "tools/java/E2Trace.java"
    entry = classes / source.name
    additions = ', "WIFI_AP_MODE_DECISION", "WIFI_AP_E3_DECISION"'
    if detail:
        additions += ', "WIFI_AP_D4_DECISION", "WIFI_AP_ENERGY_MODE_DECISION"'
    text = replace_once(source.read_text(encoding="utf-8"), '"WIFI_EXTERNAL_CCA");',
                        '"WIFI_EXTERNAL_CCA"' + additions + ");")
    # REPORT demand lines are not used by the existing packet / BWmap auditor.
    text = replace_once(text, "        private void finish() {", '''        @Override
        public void println(String line) {
            if (!line.startsWith("node=MFU event=TCONT_DEMAND ")) {
                super.println(line);
            }
        }

        private void finish() {''')
    entry.write_text(text, encoding="utf-8")
    subprocess.run(["javac", "--release", "11", "-encoding", "UTF-8", "-cp", str(JAR), "-d", str(classes),
                    str(entry)], check=True, cwd=ROOT)
    version = sha256(JAR.read_bytes() + entry.read_bytes()).digest()
    command = ["java", "-Xmx650m", "-XX:ActiveProcessorCount=2", "-cp", os.pathsep.join((str(JAR), str(classes))), "E2Trace"]
    return command, version


def verify_thresholds(rows, actual, options):
    if actual not in (FIXED, HYST):
        return
    targets = {r["sfu_id"]: r["current_mode"] for r in events(rows, "WIFI_AP_MODE_INITIAL")}
    estimates = {}
    for row in events(rows, "WIFI_AP_MODE_DECISION"):
        sfu = row["sfu_id"]
        arrival = float(row["arrival_mbps"])
        rate = estimates[sfu] + .25 * (arrival - estimates[sfu]) if sfu in estimates else arrival
        require(abs(rate - float(row["ewma_mbps"])) < 1e-10, f"Unexpected threshold EWMA: {row}")
        estimates[sfu] = rate
        if actual == FIXED:
            target = "HCM" if rate > float(options["wifi.ap.control.threshold.mbps"]) else "LCM"
        else:
            lower = float(options["wifi.ap.control.hysteresis.lower.mbps"])
            upper = float(options["wifi.ap.control.hysteresis.upper.mbps"])
            target = "HCM" if rate > upper else "LCM" if rate < lower else targets[sfu]
        require(row["policy"] == actual and row["target_mode"] == target, f"Invalid threshold target: {row}")
        targets[sfu] = target


def observed_prefix(rows, end):
    # Exclude the boundary itself, where the stop-interference treatment can change CCA immediately.
    observed = [row for row in rows if "event" in row
                and (int(row["time_ns"]) if "time_ns" in row else time_ns(row)) < end]
    return sha256(repr(observed).encode()).hexdigest()


def retain_scope(row):
    return row["sfu_id"] == "ALL" or (row["direction"], row["ac"]) == ("BOTH", "ALL")


def audit_trial(scenario, seed, policy, cfg, stem, fixture):
    case = scenario.case
    rows = parse_trace(stem.with_suffix(".log").read_text(encoding="utf-8"))
    actual = cfg["wifi.ap.control.policy"]
    verify_thresholds(rows, actual, cfg)
    meta, metrics, timeline = summarize_run(case, seed, actual, stem, stem.with_suffix(".sha256").read_text().strip(),
                                            case.group == "04-joint" and seed == FORMAL_SEEDS[0],
                                            fixture=fixture, cfg=cfg, rows=rows)
    end = case.window_us * 1000
    network = next(r for r in metrics if tuple(r[k] for k in ("sfu_id", "direction", "ac")) == NETWORK)
    scanned = "wifi.channel.scan.schedule" in cfg
    require(scanned or network["scan_uj"] == 0, f"{stem}: scan-free controller charged for scanning")
    if scenario.continue_rf:
        require(network["settlement_end_ns"] < scenario.rf_stop_us * 1000,
                f"{stem}: RF stops before proven business settlement; extend both arms together")
        require(network["unsettled_final"] == 0, f"{stem}: continuation ended before all packets settled")
    network["window_trace_sha256"] = observed_prefix(rows, end) if case.group == "04-joint" or case.name.endswith("-35") or scenario.continue_rf else ""
    extra, _ = control_metrics(rows, end)
    network.update(extra)
    network["switches_full"] = len(events(rows, "WIFI_AP_SWITCH_END"))
    for record in metrics:
        if "hcm_ns" in record:
            length = end * (case.sfus if record["sfu_id"] == "ALL" else 1)
            lcm = length - record["hcm_ns"] - record["switch_ns"]
            require(lcm >= 0, f"{stem}: inconsistent LCM/HCM residency")
            record.update(lcm_pct=100 * lcm / length, switch_time_pct=100 * record["switch_ns"] / length)
    meta.update(policy=policy, actual_policy=actual, reference_scenario=scenario.reference, scan_enabled=scanned,
                rf_continues_in_drain=scenario.continue_rf, rf_stop_us=scenario.rf_stop_us,
                threshold_mbps=cfg.get("wifi.ap.control.threshold.mbps") if actual == FIXED else None,
                lower_mbps=cfg.get("wifi.ap.control.hysteresis.lower.mbps"), upper_mbps=cfg.get("wifi.ap.control.hysteresis.upper.mbps"),
                rf_sha256=sha256(cfg["wifi.channel.interference.timeline"].encode()).hexdigest())
    records = [{key: float(value) if hasattr(value, "as_tuple") else value for key, value in r.items()} | meta
               for r in metrics if retain_scope(r)]
    return records, [dict(scenario=case.name, seed=seed, policy=policy, **interval) for interval in timeline]


def run_batch(job):
    scenario, seed, suite, tuning, runner, version = job
    directory = WORK / suite / scenario.case.name / str(seed)
    directory.mkdir(parents=True, exist_ok=True)
    fixture = packet_fixture(scenario, seed)
    shared = scenario_settings(scenario, seed, fixture)
    pending, args, configs = [], [], {}
    for policy in scenario.policies:
        stem = directory / policy
        cfg = shared | policy_overrides(scenario, policy, tuning)
        configs[policy] = cfg, stem
        props, log, stamp = (stem.with_suffix(suffix) for suffix in (".properties", ".log", ".sha256"))
        write_properties(props, cfg)
        signature = sha256(version + props.read_bytes()).hexdigest()
        if log.is_file() and stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == signature:
            continue
        part = stem.with_suffix(".log.part")
        args.extend((str(props), str(part)))
        pending.append((part, log, stamp, signature))
    if args:
        subprocess.run([*runner, *args], cwd=ROOT, check=True, timeout=360)
        for part, log, stamp, signature in pending:
            part.replace(log)
            stamp.write_text(signature + "\n", encoding="utf-8")
    records, timeline = [], []
    for policy, (cfg, stem) in configs.items():
        audited, intervals = audit_trial(scenario, seed, policy, cfg, stem, fixture)
        records.extend(audited)
        timeline.extend(intervals)
    require(len({(r["input_sha256"], r["rf_sha256"]) for r in records}) == 1,
            f"Unpaired actual packet inputs or RF timeline: {directory}")
    return records, timeline


def calibrate(rows):
    cells = {(r["scenario"], r["seed"], r["policy"], r["ac"]): r for r in rows
             if (r["sfu_id"], r["direction"]) == ("ALL", "BOTH")}
    policies = sorted({r["policy"] for r in rows})
    scores = []
    for policy in policies:
        shortfall = [0.0]
        energy, switches = [], []
        for scenario in training():
            case = scenario.case.name
            chosen = [cells[case, seed, policy, "ALL"] for seed in DEVELOPMENT_SEEDS]
            base = [cells[case, seed, FIXED, "ALL"] for seed in DEVELOPMENT_SEEDS]
            for metric in ("window_bits", "final_bits"):
                shortfall.append(100 * (1 - VOLUME_TOLERANCE - mean(a[metric] / b[metric] for a, b in zip(chosen, base))))
            for ac in ("VO", "VI"):
                delta = mean(cells[case, seed, policy, ac]["on_time_pct"] - cells[case, seed, FIXED, ac]["on_time_pct"]
                             for seed in DEVELOPMENT_SEEDS)
                shortfall.append(-PRIORITY_MARGIN_PP - delta)
            energy.extend(a["complete_uj"] / b["complete_uj"] for a, b in zip(chosen, base))
            switches.extend(a["switches"] for a in chosen)
        family = "hysteresis" if policy.startswith(HYST) else "fixed"
        scores.append(dict(family=family, policy=policy, largest_shortfall_pp=max(shortfall),
                           mean_full_energy_ratio=mean(energy), mean_switches=mean(switches), selected=False))
    for family in ("fixed", "hysteresis"):
        best = min((r for r in scores if r["family"] == family),
                   key=lambda r: (r["largest_shortfall_pp"], r["mean_full_energy_ratio"], r["mean_switches"], r["policy"]))
        best["selected"] = True
    return scores


def frozen_tuning(path=FROZEN_TUNING):
    chosen = {r["family"]: r["policy"] for r in read_rows(path) if str(r["selected"]) == "True"}
    fixed = 31 if chosen["fixed"] == FIXED else int(chosen["fixed"].split("-")[1])
    lower, upper = map(int, chosen["hysteresis"].split("-")[1:])
    return dict(fixed=fixed, lower=lower, upper=upper)


def replay(suite, workers, runner, version, tuning=None, *, output=OUT):
    selected = tuple(training() if suite == "calibration" else formal())
    if suite == "crossover":
        selected = tuple(e for e in selected if e.policies == STATIC)
    seeds = DEVELOPMENT_SEEDS if suite == "calibration" else FORMAL_SEEDS
    all_seeds = DEVELOPMENT_SEEDS + FORMAL_SEEDS + E2_SEEDS + E2_PILOT + E3_SEEDS + E3_DEVELOPMENT + E4_SEEDS + E4_DEVELOPMENT
    require(len(all_seeds) == len(set(all_seeds)), "Calibration or formal seeds overlap previous experiments")
    start = monotonic()
    total = len(selected) * len(seeds)
    print(f"E5 {suite}: {len(seeds) * sum(len(exp.policies) for exp in selected)} Java runs, {total} paired batches", flush=True)
    target = "calibration" if suite == "calibration" else "formal"
    jobs = ((e, seed, target, tuning or {}, runner, version) for e in selected for seed in seeds)
    records, intervals = [], []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for i, (batch, timeline) in enumerate(pool.map(run_batch, jobs, chunksize=1), 1):
            records.extend(batch)
            intervals.extend(timeline)
            if i % 25 == 0 or i == total:
                print(f"E5 {suite}: completed and audited {i}/{total}, {monotonic() - start:.1f}s", flush=True)
    if suite == "calibration":
        results = calibrate(records)
        save(output / "threshold-calibration.csv", results)
        save(output / "calibration-seeds.csv", [r for r in records if (r["sfu_id"], r["direction"]) == ("ALL", "BOTH")
                                               and r["ac"] in ("ALL", "VO", "VI")])
        print(f"E5 frozen thresholds: {frozen_tuning(output / 'threshold-calibration.csv')}", flush=True)
        return
    from e5_stats import export

    export(selected, records, intervals, crossover_only=suite == "crossover", output=output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("all", "calibration", "crossover", "formal"), default="all")
    parser.add_argument("--workers", type=int, default=9)
    parser.add_argument("--output", type=Path, help="New experiment directory for final tables")
    args = parser.parse_args()
    require(args.workers > 0, "At least one worker is required")
    if args.output is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S%f")
        args.output = OUT.parent / f"{stamp}-e5-{args.suite}"
    try:
        args.output.mkdir(parents=True)
    except FileExistsError:
        parser.error(f"Choose a new experiment directory: {args.output}")
    runner, version = compile_runner()
    calibration = args.output / "threshold-calibration.csv"
    if args.suite in ("all", "calibration"):
        replay("calibration", args.workers, runner, version, output=args.output)
    elif args.suite == "formal":
        calibration.write_bytes(FROZEN_TUNING.read_bytes())
    if args.suite in ("all", "formal", "crossover"):
        suite = "formal" if args.suite == "all" else args.suite
        tuning = frozen_tuning(calibration) if suite != "crossover" else None
        replay(suite, args.workers, runner, version, tuning, output=args.output)
