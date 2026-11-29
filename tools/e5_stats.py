"""Summarize E5 runs with paired seed differences and interpolate only within shared service ranges."""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from itertools import pairwise
from math import log10
from random import Random
from statistics import mean

from e2_analyze import interval, save
from e2_metrics import NETWORK, quantile
from e5_design import B3, E3, FIXED, FIXED_TUNED, FORMAL_SEEDS, HCM, LCM, STATIC, formal
from e5_design import BASE_SINR_DB, CCA_DBM, NOISE_DBM, RF_LEVELS
from pon_experiment_io import require

METRICS = (
    "offered_mbps", "goodput_mbps", "goodput_mbps_per_ap", "power_w_per_ap", "total_uj", "drain_uj", "complete_uj",
    "scan_uj", "nj_per_success_bit", "nj_per_final_bit", "window_bits", "final_bits", "final_success_pct", "on_time_pct",
    "p95_ms", "p99_ms", "jitter_ms", "drop_pct", "dropped_final", "backlog_window", "unsettled_final", "switches",
    "lcm_pct", "hcm_pct", "switch_time_pct", "switches_full", "external_busy_pct", "drain_ns", "optical_mean_us",
    "pon_data_util_pct", "sinr_errors", "retries",
)
ENERGY = ("total_uj", "complete_uj", "nj_per_success_bit", "nj_per_final_bit")
SCOPE = ("sfu_id", "direction", "ac")
BOOTSTRAPS = 1200


def scope(row):
    return tuple(row[k] for k in SCOPE)


def by_case(records):
    result = defaultdict(dict)
    for r in records:
        key = scope(r) + (r["seed"],)
        trial = (r["scenario"], r["policy"])
        require(key not in result[trial], f"Duplicate observed result: {trial}, {key}")
        result[trial][key] = r
    return result


def group_stats(index, scenario, policy):
    samples = defaultdict(list)
    for key, row in index[scenario, policy].items():
        for metric in METRICS:
            if row.get(metric) is not None:
                samples[key[:3], metric].append(row[metric])
    return [dict(scenario=scenario, policy=policy, **dict(zip(SCOPE, subset)), metric=metric) | interval(values)
            for (subset, metric), values in samples.items()]


def contrasts(index, scenario, policy, reference, baseline, comparison):
    test, control = index[scenario, policy], index[reference, baseline]
    require(test.keys() == control.keys(), f"Incomplete paired scopes: {scenario}/{policy} and {reference}/{baseline}")
    samples = defaultdict(list)
    for key, current in test.items():
        previous = control[key]
        require(current["input_sha256"] == previous["input_sha256"], f"Unpaired Java inputs: {scenario}, {key}")
        if comparison != "rf-continued":
            require(current["rf_sha256"] == previous["rf_sha256"], f"Unpaired RF fixture: {scenario}, {key}")
        if comparison == "rf-continued" and key[:3] == NETWORK:
            require(current["window_trace_sha256"] and current["window_trace_sha256"] == previous["window_trace_sha256"],
                    f"RF continuation changed pre-cutoff causal events: {scenario}, {key}")
        for metric in METRICS:
            a, b = current.get(metric), previous.get(metric)
            if a is None or b is None:
                continue
            samples[key[:3], metric].append(a - b)
            if metric in ENERGY and b > 0:
                samples[key[:3], metric + "_saving_pct"].append(100 * (b - a) / b)
    return [dict(scenario=scenario, reference_scenario=reference, policy=policy, baseline=baseline,
                 comparison=comparison, **dict(zip(SCOPE, subset)), metric=metric) | interval(values)
            for (subset, metric), values in samples.items()]


def service_check(index, scenario, baseline):
    def get(ac, seed, policy):
        return index[scenario, policy][("ALL", "BOTH", ac, seed)]

    test = [get("ALL", seed, E3) for seed in FORMAL_SEEDS]
    control = [get("ALL", seed, baseline) for seed in FORMAL_SEEDS]
    both = list(zip(test, control))
    savings = lambda key: [100 * (b[key] - a[key]) / b[key] for a, b in both]
    complete, window = interval(savings("complete_uj")), interval(savings("total_uj"))
    goodput_ratio = mean(a["window_bits"] / b["window_bits"] for a, b in both)
    final_ratio = mean(a["final_bits"] / b["final_bits"] for a, b in both)
    drop_delta = mean(a["drop_pct"] - b["drop_pct"] for a, b in both)
    backlog_delta = mean(100 * (a["backlog_window"] - b["backlog_window"]) / b["generated"] for a, b in both)
    timed = {ac: mean(get(ac, seed, E3)["on_time_pct"] - get(ac, seed, baseline)["on_time_pct"] for seed in FORMAL_SEEDS)
             for ac in ("ALL", "VO", "VI")}
    comparable_volume = min(goodput_ratio, final_ratio) >= .99 and drop_delta <= 1 and backlog_delta <= 1
    comparable_qos = min(timed.values()) >= -1
    if complete["ci95_low"] > 0 and comparable_volume and comparable_qos:
        interpretation = "COMPARABLE_SAVING"
    elif complete["ci95_low"] > 0 and not comparable_volume:
        interpretation = "LESS_SERVICE"
    elif complete["ci95_low"] > 0 and not comparable_qos:
        interpretation = "QOS_TRADEOFF"
    elif window["ci95_low"] > 0:
        interpretation = "WINDOW_ONLY"
    elif complete["ci95_high"] < 0:
        interpretation = "MORE_ENERGY"
    else:
        interpretation = "INCONCLUSIVE"
    return dict(scenario=scenario, policy=E3, baseline=baseline, interpretation=interpretation,
                window_goodput_ratio=goodput_ratio, final_bits_ratio=final_ratio, drop_delta_pp=drop_delta,
                backlog_delta_pp=backlog_delta, on_time_delta_pp=timed["ALL"], vo_delta_pp=timed["VO"],
                vi_delta_pp=timed["VI"], window_saving_pct=window["mean"], window_saving_ci95_low=window["ci95_low"],
                complete_saving_pct=complete["mean"], complete_saving_ci95_low=complete["ci95_low"],
                complete_saving_ci95_high=complete["ci95_high"])


def curve_point(rows):
    return dict(goodput=mean(r["goodput_mbps"] for r in rows), power=mean(r["power_w_per_ap"] for r in rows),
                window_fraction=mean(r["window_bits"] / r["offered_bits"] for r in rows),
                offered=mean(r["offered_mbps"] for r in rows), on_time=mean(r["on_time_pct"] for r in rows),
                final_pct=mean(r["final_success_pct"] for r in rows),
                backlog=mean(r["backlog_window"] / r["generated"] for r in rows))


def comparable(low, high):
    return (min(low["window_fraction"], high["window_fraction"]) >= .99
            and min(low["on_time"], high["on_time"], low["final_pct"], high["final_pct"]) >= 99
            and abs(low["on_time"] - high["on_time"]) <= 1
            and abs(low["goodput"] - high["goodput"]) <= .01 * low["offered"])


def curve_row(load, low, high):
    return dict(configured_load_mbps=load, comparable=comparable(low, high),
                **{f"{mode}_{key}": value for mode, values in (("lcm", low), ("hcm", high)) for key, value in values.items()})


def shared_segments(points):
    current = []
    for p in points:
        if not p["comparable"]:
            if len(current) >= 2:
                yield current
            current = []
            continue
        if current and any(p[mode] <= current[-1][mode] for mode in ("lcm_goodput", "hcm_goodput")):
            if len(current) >= 2:
                yield current
            current = []
        current.append(p)
    if len(current) >= 2:
        yield current


def interpolation(xs, ys, x):
    at = min(len(xs) - 2, bisect_right(xs, x) - 1)
    slope = (ys[at + 1] - ys[at]) / (xs[at + 1] - xs[at])
    return ys[at] + slope * (x - xs[at])


def intersections(points):
    """Use actual goodput as x and search only within common, contiguous service support."""
    eligible, roots = [], []
    for segment in shared_segments(points):
        lx, hx = ([p[f"{mode}_goodput"] for p in segment] for mode in ("lcm", "hcm"))
        ly, hy = ([p[f"{mode}_power"] for p in segment] for mode in ("lcm", "hcm"))
        start, stop = max(lx[0], hx[0]), min(lx[-1], hx[-1])
        if start >= stop:
            continue
        knots = sorted({start, stop, *(x for x in lx + hx if start < x < stop)})
        gaps = [interpolation(hx, hy, x) - interpolation(lx, ly, x) for x in knots]
        eligible.extend(zip(knots, gaps))
        for i, ((a, left), (b, right)) in enumerate(pairwise(zip(knots, gaps))):
            if left * right < 0:
                roots.append(a + left * (b - a) / (left - right))
            elif right == 0 and left != 0 and i + 2 < len(gaps) and left * gaps[i + 2] < 0:
                roots.append(b)
    return eligible, roots


def crossover_stats(records):
    all_curves, crossing, capacity = [], [], []
    subsets = defaultdict(dict)
    for row in records:
        if not row["scenario"].removeprefix("b3-").startswith("cross-") or scope(row) != NETWORK:
            continue
        subsets[row["power_profile"], row["rf"]][row["configured_load_mbps"], row["policy"], row["seed"]] = row
    for (profile, band), lookup in subsets.items():
        loads = sorted({k[0] for k in lookup})

        def curve(seed_samples):
            return [curve_row(load, *(curve_point([lookup[load, mode, seed] for seed in seed_samples]) for mode in STATIC))
                    for load in loads]

        points = curve(FORMAL_SEEDS)
        all_curves.extend(dict(power_profile=profile, rf=band, **r) for r in points)
        eligible, roots = intersections(points)
        rng = Random(f"E5-crossover:{profile}:{band}")
        boot = [intersections(curve(rng.choices(FORMAL_SEEDS, k=len(FORMAL_SEEDS))))[1] for _ in range(BOOTSTRAPS)]
        coverage = 100 * sum(bool(r) for r in boot) / BOOTSTRAPS
        for id_, root in enumerate(roots or (None,), 1):
            nearest = [min(r, key=lambda x: abs(x - root)) for r in boot if r] if root is not None else []
            crossing.append(dict(power_profile=profile, rf=band, crossing_index=id_, common_min_mbps=min((x for x, _ in eligible), default=None),
                                 common_max_mbps=max((x for x, _ in eligible), default=None), crossover_mbps=root,
                                 smallest_hcm_minus_lcm_w=min((d for _, d in eligible), default=None),
                                 largest_hcm_minus_lcm_w=max((d for _, d in eligible), default=None),
                                 bootstrap_crossover_pct=coverage, bootstrap_n=len(nearest),
                                 bootstrap_ci95_low=quantile(nearest, .025) if nearest else None,
                                 bootstrap_ci95_high=quantile(nearest, .975) if nearest else None))
        for policy, mode in ((LCM, "lcm"), (HCM, "hcm")):
            high = points[-3:]
            observed = [p[f"{mode}_goodput"] for p in high]
            plateau = loads[-3:] == [80, 90, 100] and max(observed) - min(observed) <= .05 * mean(observed) and all(
                p[f"{mode}_backlog"] >= .03 for p in high)
            plateau_values = [mean(lookup[rate, policy, seed]["goodput_mbps"] for rate in loads[-3:]) for seed in FORMAL_SEEDS]
            capacity.append(dict(power_profile=profile, rf=band, policy=policy, plateau=plateau,
                                 max_tested_offered_mbps=loads[-1], observed_peak_mbps=max(p[f"{mode}_goodput"] for p in points),
                                 goodput_at_max_mbps=points[-1][f"{mode}_goodput"],
                                 unserved_at_max_pct=100 * points[-1][f"{mode}_backlog"],
                                 **{f"plateau_{k}": v for k, v in interval(plateau_values).items()} if plateau else {}))
    return all_curves, crossing, capacity


def linear_sinr(sta_dbm):
    return BASE_SINR_DB - 10 * log10(1 + 10 ** ((sta_dbm - NOISE_DBM) / 10))


def export(scenarios, records, timeline, *, crossover_only=False, output=None):
    from e5_run import OUT
    output = OUT / "csv" if output is None else output

    index = by_case(records)
    expected = {(e.case.name, p) for e in scenarios for p in e.policies}
    require(set(index) == expected and all({k[3] for k in rows if k[:3] == NETWORK} == set(FORMAL_SEEDS)
                                            for rows in index.values()), "Incomplete or missing formal cohort")
    grouped, summaries, paired, interpretation = (defaultdict(list) for _ in range(4))
    for row in records:
        grouped[row["group"]].append(row)
    for exp in scenarios:
        case = exp.case
        for policy in exp.policies:
            summaries[case.group].extend(group_stats(index, case.name, policy))
        comparisons = [(HCM, LCM)] if exp.policies == STATIC else [(p, FIXED) for p in exp.policies if p != FIXED]
        if E3 in exp.policies:
            comparisons.extend((E3, p) for p in exp.policies if p not in (E3, FIXED))
            interpretation[case.group].extend(service_check(index, case.name, p) for p in exp.policies if p != E3)
            for seed in FORMAL_SEEDS:
                key = NETWORK + (seed,)
                fixed, tuned = (index[case.name, p][key] for p in (FIXED, FIXED_TUNED))
                if fixed["threshold_mbps"] == tuned["threshold_mbps"]:
                    require(fixed["config_sha256"] == tuned["config_sha256"]
                            and all(fixed.get(m) == tuned.get(m) for m in METRICS), "Equivalent fixed settings changed results")
        for policy, baseline in comparisons:
            paired[case.group].extend(contrasts(index, case.name, policy, case.name, baseline, "policy"))
        if exp.reference:
            kind = "power-profile" if case.power == B3 else "rf-continued"
            for policy in exp.policies:
                paired[case.group].extend(contrasts(index, case.name, policy, exp.reference, policy, kind))
    for group, rows in grouped.items():
        if crossover_only and group != "01-crossover":
            continue
        folder = output / group
        save(folder / "seeds.csv", rows)
        save(folder / "summary.csv", summaries[group])
        save(folder / "paired.csv", paired[group])
        if interpretation[group]:
            save(folder / "saving-check.csv", interpretation[group])
    if any(e.case.group == "01-crossover" for e in scenarios):
        curves, crossings, capacity = crossover_stats(records)
        save(output / "01-crossover" / "curve-points.csv", curves)
        save(output / "01-crossover" / "crossings.csv", crossings)
        save(output / "01-crossover" / "saturation.csv", capacity)
    if timeline:
        save(output / "04-joint" / "actual-modes.csv", timeline)
    settings = [dict(e.case.metadata(), rf_continues_in_drain=e.continue_rf, rf_stop_us=e.rf_stop_us,
                     reference_scenario=e.reference, policies="|".join(e.policies),
                     rf_stages=";".join(f"{r.start_us},{r.end_us},{r.band},{r.duty},{r.intensity}" for r in e.rf_stages))
                for e in formal()]
    save(output / "scenarios.csv", settings)
    save(output / "interference-levels.csv", [dict(level=level, ap_dbm=ap, sta_dbm=sta, sinr_db=linear_sinr(sta),
                                               cca_threshold_dbm=CCA_DBM, cca_busy_when_overlapping_band=ap >= CCA_DBM)
                                          for level, (ap, sta) in RF_LEVELS.items()])
    print(f"E5 exports complete: {sum(len(e.policies) for e in scenarios) * len(FORMAL_SEEDS)} runs", flush=True)
