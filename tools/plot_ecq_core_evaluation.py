"""Build the three-metric thesis comparison from the paired E5 duty-cycle runs."""

from __future__ import annotations

import argparse
import csv
from math import isclose, isfinite
from pathlib import Path

from e2_analyze import interval, save
from e5_design import DUTIES, DUTY_LOADS, E3, FIXED, FORMAL_SEEDS, INTERFERED_BANDS, duty_case
from pon_experiment_io import ROOT, require

E5_DATA = ROOT / "results/e5-interference"
SOURCE = E5_DATA / "csv/02-duty/seeds.csv"
FIGURES = E5_DATA / "figure/core-metrics"
POLICIES = {FIXED: "Benchmark", E3: "Proposed"}
BANDS = {"primary": "主信道", "secondary": "次信道"}
METRICS = {
    "ap_total_energy_j": ("energy", "AP 总能耗（J）", "J"),
    "goodput_mbps": ("throughput", "成功吞吐量（Mb/s）", "Mb/s"),
    "vo_mean_delay_ms": ("vo-delay", "VO 平均端到端时延（ms）", "ms"),
}
PACKET_COUNTS = ("generated", "offered_bits", "window_bits", "final_bits", "delivered_window", "delivered_final",
                 "dropped_final", "backlog_window", "unsettled_final")


def experiment_name(band, load, duty):
    return duty_case(band, load, duty).case.name


def select_records(source):
    cases = {experiment_name(band, load, duty): duty_case(band, load, duty).case
             for band in INTERFERED_BANDS for load in DUTY_LOADS for duty in DUTIES}
    records = {}
    with source.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            case = cases.get(row["scenario"])
            if case is None or row["policy"] not in POLICIES:
                continue
            if (row["sfu_id"], row["direction"]) != ("ALL", "BOTH") or row["ac"] not in ("ALL", "VO"):
                continue
            key = row["scenario"], int(row["seed"]), row["policy"], row["ac"]
            require(key not in records, f"Duplicate E5 scope: {key}")
            expected = {"rf": case.rf, "rf_intensity": "strong" if case.duty else "", "power_profile": "paper",
                        "configured_load_mbps": str(case.per_ap_mbps), "duty_percent": str(case.duty),
                        "window_us": "500000", "sfus": "1", "stas_per_sfu": "2", "uplink_share": "0",
                        "ac_mix": "VO/VI/BE/BK", "rf_continues_in_drain": "False", "rf_stop_us": "500000"}
            require(all(row[k] == value for k, value in expected.items()), f"Mismatched experimental conditions: {key}")
            records[key] = row
    expected_keys = {(name, seed, p, ac) for name in cases for seed in FORMAL_SEEDS for p in POLICIES for ac in ("ALL", "VO")}
    require(records.keys() == expected_keys, f"Incomplete or unexpected E5 cohorts: {sorted(expected_keys ^ records.keys())[:5]}")

    output = []
    traffic = {}
    for name, case in cases.items():
        for seed in FORMAL_SEEDS:
            fingerprints = {(records[name, seed, p, ac]["input_sha256"], records[name, seed, p, ac]["rf_sha256"])
                            for p in POLICIES for ac in ("ALL", "VO")}
            require(len(fingerprints) == 1, f"Unpaired packet input or interference: {name}/{seed}")
            input_hash, rf_hash = fingerprints.pop()
            require(input_hash and rf_hash and traffic.setdefault((case.per_ap_mbps, seed), input_hash) == input_hash,
                    f"The offered workload differs across interference treatments: {name}/{seed}")
            for p, label in POLICIES.items():
                total, voice = (records[name, seed, p, ac] for ac in ("ALL", "VO"))
                output.append(core_record(total, voice, label))
    return output


def core_record(total, voice, label):
    where = f"{total['scenario']}/{total['seed']}/{label}"
    window, drain, complete = (float(total[key]) / 1e6 for key in ("total_uj", "drain_uj", "complete_uj"))
    counts = {key: int(total[key]) for key in PACKET_COUNTS}
    window_us = int(total["window_us"])
    goodput = counts["window_bits"] / window_us
    delay = float(voice["mean_ms"])
    delivered_voice = int(voice["delivered_final"])
    require(isclose(window + drain, complete, rel_tol=1e-10) and all(x >= 0 for x in (window, drain, complete)),
            f"Observation and drain energy do not reconcile: {where}")
    require(isclose(goodput, float(total["goodput_mbps"]), rel_tol=1e-10), f"Observed goodput mismatch: {where}")
    require(counts["generated"] == counts["delivered_final"] + counts["dropped_final"] + counts["unsettled_final"],
            f"Packet totals do not reconcile: {where}")
    require(int(voice["delay_samples"]) == delivered_voice > 0 and isfinite(delay) and delay >= 0,
            f"Invalid mean delay or VO sample count: {where}")
    scan = float(total["scan_uj"]) / 1e6
    require(total["actual_policy"] == total["policy"] and
            (label == "Proposed" or (total["threshold_mbps"] == "31" and scan == 0)), f"Wrong controller: {where}")
    return dict(scenario=total["scenario"], band=total["rf"], offered_load_mbps=int(total["configured_load_mbps"]),
                duty_percent=int(total["duty_percent"]), seed=int(total["seed"]), strategy=label, source_policy=total["policy"],
                ap_total_energy_j=complete, goodput_mbps=goodput, vo_mean_delay_ms=delay, vo_delay_samples=delivered_voice,
                vo_generated=int(voice["generated"]), vo_dropped=int(voice["dropped_final"]),
                vo_unsettled=int(voice["unsettled_final"]), ap_window_energy_j=window, ap_drain_energy_j=drain,
                ap_window_scan_energy_j=scan, window_us=window_us, **counts,
                drop_rate_pct=float(total["drop_pct"]), switches_window=int(total["switches"]),
                switches_total=int(total["switches_full"]), lcm_pct=float(total["lcm_pct"]), hcm_pct=float(total["hcm_pct"]),
                switch_time_pct=float(total["switch_time_pct"]), retransmissions=int(total["retries"]),
                mean_dl_mpdus_per_ppdu=float(total["dl_mean_mpdus_per_ppdu"]), input_sha256=total["input_sha256"],
                rf_sha256=total["rf_sha256"], config_sha256=total["config_sha256"], config_file=total["config_file"],
                trace_file=total["trace_file"])


def summarize(records):
    index = {(row["scenario"], row["seed"], row["strategy"]): row for row in records}
    result = []
    for band in INTERFERED_BANDS:
        for load in DUTY_LOADS:
            for duty in DUTIES:
                name = experiment_name(band, load, duty)
                for key, (_, _, unit) in METRICS.items():
                    benchmark, proposed = ([index[name, seed, p][key] for seed in FORMAL_SEEDS] for p in POLICIES.values())
                    difference = [p - b for b, p in zip(benchmark, proposed)]
                    row = dict(band=band, offered_load_mbps=load, duty_percent=duty, source_scenario=name, metric=key,
                               unit=unit, paired_n=len(difference))
                    for tag, values in (("benchmark", benchmark), ("proposed", proposed), ("proposed_minus_benchmark", difference)):
                        row.update({f"{tag}_{key}": value for key, value in interval(values).items() if key != "n"})
                    result.append(row)
    return result


def plot(rows, font_path, output=FIGURES):
    from matplotlib.ticker import MaxNLocator

    from plot_c_phase import plt, resolve_font, save as save_plot, setup_font

    font, font_face = setup_font(resolve_font(font_path))
    plt.rcParams.update({"svg.hashsalt": "ecq-core-interference", "axes.grid.axis": "y", "axes.titleweight": "bold",
                         "axes.labelsize": 11, "axes.titlesize": 12, "legend.fontsize": 10})
    series = (("benchmark", "Benchmark", "#7B548B", "--", "o", "none", 6.2),
              ("proposed", "Proposed", "#225786", "-", "s", "#225786", 3.7))
    for band in INTERFERED_BANDS:
        folder = output / band
        folder.mkdir(parents=True, exist_ok=True)
        for load in DUTY_LOADS:
            for metric, (stem, ylabel, _) in METRICS.items():
                cohort = [r for r in rows if r["offered_load_mbps"] == load and r["metric"] == metric]
                points = [r for r in cohort if r["band"] == band]
                ymax = max(r[f"{prefix}_ci95_high"] for r in cohort for prefix, *_ in series)
                fig, ax = plt.subplots(figsize=(5.8, 3.75), layout="constrained")
                for prefix, label, color, line, marker, fill, size in series:
                    values = [r[f"{prefix}_mean"] for r in points]
                    errors = [[max(0, sign * (r[f"{prefix}_ci95_{bound}"] - val)) for r, val in zip(points, values)]
                              for sign, bound in ((-1, "low"), (1, "high"))]
                    ax.errorbar([r["duty_percent"] for r in points], values, yerr=errors, label=label,
                                color=color, linestyle=line, marker=marker, markerfacecolor=fill, markersize=size,
                                linewidth=1.5, elinewidth=1, capsize=3)
                ax.set(title=f"{BANDS[band]}干扰 · {load} Mb/s", xlabel="干扰占空比（%）", ylabel=ylabel,
                       xlim=(-2.5, 52.5), ylim=(0, ymax * 1.10))
                ax.set_xticks(DUTIES)
                ax.yaxis.set_major_locator(MaxNLocator(nbins=5, min_n_ticks=4))
                fig.legend(*ax.get_legend_handles_labels(), loc="outside lower center", ncols=2, frameon=False)
                save_plot(fig, f"{load:02d}-mbps-{stem}", folder, font, font_face)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=E5_DATA, help="E5 experiment directory")
    parser.add_argument("--font", type=Path)
    parser.add_argument("--seeds-only", type=Path, metavar="CSV", help="Export the selected E5 seed records without plotting")
    args = parser.parse_args()
    records = select_records(args.data / "csv/02-duty/seeds.csv")
    if args.seeds_only is not None:
        save(args.seeds_only, records)
        print(f"Exported {len(records)} records from {len(records) // 2} seed pairs.")
        return
    summary = summarize(records)
    save(args.data / "csv/core-metrics/summary.csv", summary)
    plot(summary, args.font, args.data / "figure/core-metrics")
    print(f"Verified {len(records) // 2} seed pairs and generated {len(summary) // len(DUTIES)} figures in PNG and SVG.")


if __name__ == "__main__":
    main()
