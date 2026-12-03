"""Run the paired CCA × A-MPDU crossover experiment on the full Poisson grid."""

from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from hashlib import sha256
from itertools import product
from pathlib import Path
from statistics import mean, median
from time import monotonic

import numpy as np

from ca_sdps_design import FORMAL_SEEDS, HCM, LCM, PAPER_INTERVAL_US, PAPER_PACKET_BYTES, POWERS, build_scenarios
from ca_sdps_run import SEED_COLUMNS, _ols_intersection, compile_trace_runner, evaluate_batch, mean_ci95
from pon_experiment_io import ROOT, create_experiment_directory, require, write_csv


RF = ("clear", "primary", "wide", "secondary")
MODES = (LCM, HCM)
GRID = tuple(product(PAPER_PACKET_BYTES, PAPER_INTERVAL_US))
ON, OFF = "ba24-mpdu8", "ack24-ampdu-off"
VARIANTS = (ON, OFF)
ANCHOR = (900, 300)
STATE_COLS = ("idle_pct", "tx_pct", "rx_pct")
SEED_FIELDS = (*SEED_COLUMNS, "config_variant", "ampdu_enabled", "ampdu_max_mpdus",
               "ack_rate_mbps", "packet_bytes", "interval_us", *STATE_COLS)


def batches():
    scenarios = defaultdict(list)
    for scene in build_scenarios("01-crossover"):
        if scene.rf in RF:
            cell = scene.packet_bytes, scene.interval_us
            scenarios[cell].extend((scene, replace(scene, name=scene.name + "-no-ampdu",
                                                    ampdu_enabled=False, ampdu_max_mpdus=1,
                                                    config_variant=OFF)))
    for cell in GRID:
        for seed in FORMAL_SEEDS:
            yield [(scene, seed, mode) for scene in scenarios[cell] for mode in MODES]


def analyze(rows):
    by_run = {}
    by_curve = defaultdict(list)
    for row in rows:
        variant, rf, mode = (row[key] for key in ("config_variant", "rf", "policy"))
        cell = row["packet_bytes"], row["interval_us"]
        key = variant, rf, mode, cell, row["seed"]
        require(key not in by_run, f"Duplicate simulation: {key}")
        row["ampdu_enabled"] = variant == ON
        by_run[key] = row
        by_curve[variant, rf, mode].append(row)
        require(variant == ON or row["dl_mean_mpdus_per_ppdu"] == 1, f"Aggregated PPDU with A-MPDU off: {key}")
        require(abs(sum(row[k] for k in STATE_COLS) - 100) < 0.0002, f"Static mode airtime mismatch: {key}")

    for cell, seed in product(GRID, FORMAL_SEEDS):
        group = [by_run[variant, rf, mode, cell, seed] for variant, rf, mode in product(VARIANTS, RF, MODES)]
        require(len({r["input_sha256"] for r in group}) == 1, f"Unpaired traffic: {cell}, {seed}")
        for rf in RF:
            require(len({r["rf_sha256"] for r in group if r["rf"] == rf}) == 1, f"Unpaired RF: {rf}, {cell}, {seed}")

    # Resample each flow grid cell together across all modes, seeds, RF states and MAC variants.
    picks = np.random.default_rng(261203).integers(0, len(GRID), size=(1_000, len(GRID)))
    boot_fits = {}
    for variant, rf, mode in product(VARIANTS, RF, MODES):
        grid_stats = []
        for cell in GRID:
            gr = [by_run[variant, rf, mode, cell, seed] for seed in FORMAL_SEEDS]
            x = np.asarray([r["goodput_mbps"] for r in gr])
            y = np.asarray([r["power_w_per_ap"] for r in gr])
            grid_stats.append((x.sum(), y.sum(), x @ x, x @ y))
        sx, sy, sxx, sxy = np.array(grid_stats)[picks].sum(axis=1).T
        n = len(GRID) * len(FORMAL_SEEDS)
        slope = (sxy - sx * sy / n) / (sxx - sx * sx / n)
        boot_fits[variant, rf, mode] = (sy - slope * sx) / n, slope

    draws = {}
    crossings = []
    for variant, rf in product(VARIANTS, RF):
        lcm, hcm = ([(r["goodput_mbps"], r["power_w_per_ap"]) for r in by_curve[variant, rf, mode]]
                    for mode in MODES)
        cross, fit_l, fit_h = _ols_intersection(lcm, hcm)
        x_min = max(min(x for x, _ in pts) for pts in (lcm, hcm))
        x_max = min(max(x for x, _ in pts) for pts in (lcm, hcm))
        i_l, s_l = boot_fits[variant, rf, LCM]
        i_h, s_h = boot_fits[variant, rf, HCM]
        with np.errstate(divide="ignore", invalid="ignore"):
            samples = (i_h - i_l) / (s_l - s_h)
        draws[variant, rf] = samples
        lo, hi = interval(samples)
        crossings.append(dict(config_variant=variant, rf=rf, crossover_mbps=cross,
                              common_min_mbps=x_min, common_max_mbps=x_max,
                              supported_in_common_range=cross is not None and x_min <= cross <= x_max,
                              crossover_ci95_low=lo, crossover_ci95_high=hi,
                              lcm_intercept_w=fit_l[0], lcm_slope=fit_l[1], lcm_r2=fit_l[2],
                              hcm_intercept_w=fit_h[0], hcm_slope=fit_h[1], hcm_r2=fit_h[2]))

    by_cross = {(r["config_variant"], r["rf"]): r for r in crossings}
    effects = []
    for rf in RF[1:]:
        config_effects = {}
        for variant in VARIANTS:
            base, cca = by_cross[variant, "clear"], by_cross[variant, rf]
            if base["supported_in_common_range"] and cca["supported_in_common_range"]:
                config_effects[variant] = cca["crossover_mbps"] - base["crossover_mbps"]
        on = draws[ON, rf] - draws[ON, "clear"]
        off = draws[OFF, rf] - draws[OFF, "clear"]
        row = {"rf": rf}
        for label, variant, values in (("ampdu8", ON, on), ("off", OFF, off)):
            shift = config_effects.get(variant)
            lo, hi = interval(values) if shift is not None else (None, None)
            row.update({f"{label}_shift_mbps": shift, f"{label}_shift_ci95_low": lo,
                        f"{label}_shift_ci95_high": hi})
        atten = config_effects[OFF] - config_effects[ON] if len(config_effects) == 2 else None
        lo, hi = interval(off - on) if atten is not None else (None, None)
        effects.append(dict(row, off_minus_ampdu8_shift_mbps=atten,
                            off_minus_ampdu8_ci95_low=lo, off_minus_ampdu8_ci95_high=hi))

    anchor = []
    for variant, rf, mode in product(VARIANTS, RF, MODES):
        treated = [by_run[variant, rf, mode, ANCHOR, seed] for seed in FORMAL_SEEDS]
        clear = [by_run[variant, "clear", mode, ANCHOR, seed] for seed in FORMAL_SEEDS]
        item = dict(config_variant=variant, rf=rf, policy=mode, packet_bytes=ANCHOR[0], interval_us=ANCHOR[1])
        for metric in ("dl_mean_mpdus_per_ppdu", "power_w_per_ap", "goodput_mbps", "mean_delay_ms",
                       "final_success_pct", "sinr_errors", "retries", *STATE_COLS):
            item[f"{metric}_mean"] = mean(r[metric] for r in treated)
            delta, half = mean_ci95([a[metric] - b[metric] for a, b in zip(treated, clear)])
            item[f"{metric}_vs_clear"] = delta
            item[f"{metric}_vs_clear_ci95_halfwidth"] = half
        anchor.append(item)

    unit_cost = []
    for variant, rf, mode in product(VARIANTS, RF[1:], MODES):
        idle = float(POWERS["paper"]["lcm" if mode == LCM else "hcm"][0])
        changes = []
        for cell, seed in product(GRID, FORMAL_SEEDS):
            a, b = (by_run[variant, band, mode, cell, seed] for band in (rf, "clear"))
            changes.append(1_000 * ((a["power_w_per_ap"] - idle) / a["goodput_mbps"]
                                    - (b["power_w_per_ap"] - idle) / b["goodput_mbps"]))
        unit_cost.append(dict(config_variant=variant, rf=rf, policy=mode, paired_cells_and_seeds=len(changes),
                              mean_delta_nj_per_bit=mean(changes), median_delta_nj_per_bit=median(changes),
                              min_delta_nj_per_bit=min(changes), max_delta_nj_per_bit=max(changes)))

    return (("crossovers", crossings), ("paired-cca-shifts", effects), ("anchor-900B-300us", anchor),
            ("paired-dynamic-energy-per-bit", unit_cost))


def interval(values):
    finite = values[np.isfinite(values)]
    if not len(finite):
        return None, None
    lo, hi = np.quantile(finite, (0.025, 0.975))
    return float(lo), float(hi)


def write_results(rows, destination, jar, wall_seconds):
    analysis = analyze(rows)
    output = create_experiment_directory(ROOT / "results", destination)
    csv_dir = output / "csv"
    csv_dir.mkdir()
    write_csv(csv_dir / "cca-ampdu-seeds.csv", SEED_FIELDS, [{k: r[k] for k in SEED_FIELDS} for r in rows])
    for name, data in analysis:
        write_csv(csv_dir / f"{name}.csv", tuple(data[0]), data)
    files = ("tools/run_ca_sdps_cca_ablation.py", "tools/ca_sdps_run.py", "tools/ca_sdps_design.py", "tools/java/CaTrace.java")
    manifest = dict(experiment="CCA A-MPDU factorial", rf=list(RF), seeds=list(FORMAL_SEEDS),
                    cca_duty_pct=35, cca_period_us=4_000, packet_bytes=list(PAPER_PACKET_BYTES),
                    poisson_mean_interval_us=list(PAPER_INTERVAL_US), runs=len(rows),
                    on="A-MPDU max 8, BA 24 Mb/s for aggregates", off="A-MPDU disabled, ACK 24 Mb/s",
                    power="500 ms AP energy / 500 ms", fit="separate all-point OLS vs observed Goodput",
                    bootstrap="1000 paired grid cell draws across RF, policy and aggregation; RNG seed 261203",
                    dynamic_energy="(average power - mode idle power) / window Goodput; CCA minus paired clear",
                    jar_sha256=sha256(jar.read_bytes()).hexdigest(),
                    source_sha256={file: sha256((ROOT / file).read_bytes()).hexdigest() for file in files},
                    wall_seconds=round(wall_seconds, 2))
    (csv_dir / "experiment-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(rows)} simulations: {output}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jar", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("--output must be a new result directory")
    work = args.work.resolve()
    jar = args.jar.resolve()
    command = compile_trace_runner(jar, work)
    jobs = [(batch, command, work) for batch in batches()]
    started = monotonic()
    rows = []
    print(f"Running {sum(len(batch) for batch, _, _ in jobs)} simulations", flush=True)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for done, batch_rows in enumerate(pool.map(evaluate_batch, jobs), 1):
            rows.extend(batch_rows)
            if done % 20 == 0:
                print(f"{done}/{len(jobs)} paired cells, {len(rows)} simulations, {monotonic() - started:.1f} s", flush=True)

    write_results(rows, args.output, jar, monotonic() - started)


if __name__ == "__main__":
    main()
