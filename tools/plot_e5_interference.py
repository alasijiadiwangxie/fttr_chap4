"""Plot the six E5 thesis figures from the audited Java simulation CSV files."""

from __future__ import annotations

import argparse
from pathlib import Path

from e5_design import DUTIES, DUTY_LOADS, E3, FIXED, FIXED_TUNED, FORMAL_SEEDS, HCM, HYST, INTENSITIES, LCM, MAIN, PAPER
from e5_design import JOINT_STAGES, WINDOW_US, duty_case, intensity_case
from e5_run import OUT, frozen_tuning
from e5_stats import shared_segments
from plot_c_phase import plt, read_csv, resolve_font, save, setup_font
from plot_e4_thesis import interval_values, legend

COLORS = {LCM: "#188a8a", HCM: "#c55c2d", FIXED: "#8f69aa", FIXED_TUNED: "#a08139", HYST: "#69913c", E3: "#244578"}
RF_LABELS = {"clear": "无干扰", "primary": "主信道", "secondary": "次信道", "wide": "宽带"}
MARKERS = ("o", "s", "^", "v", "P", "D")


def labels(tuning):
    return {LCM: "固定 LCM", HCM: "固定 HCM", FIXED: "固定阈值 31", FIXED_TUNED: f"标定固定阈值 {tuning['fixed']}",
            HYST: f"双阈值 {tuning['lower']}/{tuning['upper']}", E3: "ECQ-SDPS E3"}


def shown_policies(tuning):
    # Two identical fixed-threshold series would obscure each other.
    return tuple(p for p in MAIN if tuning["fixed"] != 31 or p != FIXED_TUNED)


def summary_index(rows):
    return {(r["scenario"], r["policy"], r["metric"], r["ac"]): r for r in rows
            if r["sfu_id"] == "ALL" and r["direction"] == "BOTH"}


def pair_index(rows):
    return {(r["scenario"], r["policy"], r["metric"]): r for r in rows
            if (r["sfu_id"], r["direction"], r["ac"], r["baseline"], r["comparison"]) == ("ALL", "BOTH", "ALL", FIXED, "policy")}


def error_line(ax, x, series, policy, label):
    y, err = interval_values(series)
    ax.errorbar(x, y, yerr=err, color=COLORS[policy], label=label, marker=MARKERS[MAIN.index(policy)], capsize=2.6,
                linewidth=2.1 if policy == E3 else 1.35, markersize=4.6)


def crossover(curves, estimated):
    fig, axes = plt.subplots(2, 2, figsize=(12.0, 7.4), layout="constrained", sharey=True)
    selected = [r for r in curves if r["power_profile"] == PAPER]
    powers = [float(r[f"{mode}_power"]) for r in selected for mode in ("lcm", "hcm")]
    for (band, title), ax in zip(RF_LABELS.items(), axes.flat):
        points = sorted((r for r in selected if r["rf"] == band), key=lambda r: int(r["configured_load_mbps"]))
        result = [r for r in estimated if r["rf"] == band and r["power_profile"] == PAPER]
        curve_data = [dict(comparable=r["comparable"] == "True", lcm_goodput=float(r["lcm_goodput"]),
                           hcm_goodput=float(r["hcm_goodput"])) for r in points]
        for i, segment in enumerate(shared_segments(curve_data)):
            start = max(segment[0]["lcm_goodput"], segment[0]["hcm_goodput"])
            stop = min(segment[-1]["lcm_goodput"], segment[-1]["hcm_goodput"])
            if start < stop:
                ax.axvspan(start, stop, alpha=.09, color="#2460a0", label="共同可服务范围" if i == 0 else None)
        for policy, mode, label in ((LCM, "lcm", "固定 LCM"), (HCM, "hcm", "固定 HCM")):
            ax.plot([float(r[f"{mode}_goodput"]) for r in points], [float(r[f"{mode}_power"]) for r in points],
                    color=COLORS[policy], marker="o" if mode == "lcm" else "s", markersize=3.8, linewidth=1.7, label=label)
        roots = [float(r["crossover_mbps"]) for r in result if r["crossover_mbps"]]
        for x in roots:
            ax.axvline(x, color="#333333", alpha=.58, linestyle="--", linewidth=.9)
        message = "交叉约 " + "、".join(f"{x:.1f}" for x in roots) + " Mb/s" if roots else "共同范围内未见交叉"
        ax.text(.035, .95, message, va="top", transform=ax.transAxes, color="#254563", fontsize=9,
                bbox=dict(facecolor="white", alpha=.85, linewidth=0, pad=2))
        ax.set(title=title + ("，占空比 35%" if band != "clear" else ""), xlabel="成功吞吐量（Mb/s）",
               ylabel="AP 平均功率（W）", xlim=(0, 104), ylim=(min(powers) - .18, max(powers) + .22))
    fig.suptitle("参考论文功率下的 LCM/HCM 功率交叉", fontweight="bold")
    legend(fig, axes[0, 0], ncol=3)
    return fig


def duty(savings, tuning):
    fig, axes = plt.subplots(2, 3, figsize=(14.4, 8.1), layout="constrained", sharex=True)
    names = labels(tuning)
    for i, band in enumerate(("primary", "secondary")):
        for j, load in enumerate(DUTY_LOADS):
            ax = axes[i, j]
            cases = [duty_case(band, load, d).case.name for d in DUTIES]
            ax.axhline(0, color=COLORS[FIXED], linewidth=1, label=names[FIXED])
            for policy in shown_policies(tuning):
                if policy == FIXED:
                    continue
                series = [savings[case, policy, "complete_uj_saving_pct"] for case in cases]
                error_line(ax, DUTIES, series, policy, names[policy])
            ax.set(title=f"{RF_LABELS[band]} · {load} Mb/s", xlabel="干扰占空比（%）",
                   ylabel="相对固定阈值的完整节能率（%）")
            ax.set_xticks(DUTIES)
    fig.suptitle("完整结算节能率随干扰占空比变化", fontweight="bold")
    legend(fig, axes[0, 0])
    return fig


def intensity(stats, levels, tuning):
    cases = {band: [intensity_case(band, level).case.name for level in INTENSITIES] for band in ("primary", "secondary")}
    names, policies = labels(tuning), shown_policies(tuning)
    sinr = {r["level"]: float(r["sinr_db"]) for r in levels}
    ticks = [f"{zh}\n{sinr[level]:.1f} dB" for level, zh in zip(INTENSITIES, ("弱", "中", "强"))]
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 5.1), layout="constrained", sharey=True)
    for ax, (band, sweep) in zip(axes, cases.items()):
        for policy in policies:
            error_line(ax, range(3), [stats[name, policy, "nj_per_final_bit", "ALL"] for name in sweep], policy, names[policy])
        ax.set_xticks(range(3), ticks)
        ax.set(xlabel="强度与受扰子信道下行 SINR", ylabel="完整结算单位成功比特能耗（nJ/bit）", title=RF_LABELS[band], ylim=(0, None))
    fig.suptitle("45 Mb/s 混合业务在不同干扰强度下的单位比特能耗", fontweight="bold")
    legend(fig, axes[0])
    return fig


def bars(ax, index, cases, ticks, policies, names, metric, ac="ALL"):
    width = .82 / len(policies)
    for i, policy in enumerate(policies):
        centers = [j + (i - (len(policies) - 1) / 2) * width for j in range(len(cases))]
        means, errors = interval_values([index[case, policy, metric, ac] for case in cases])
        ax.bar(centers, means, yerr=errors, capsize=2, width=width, color=COLORS[policy], label=names[policy],
               error_kw=dict(elinewidth=.7, capthick=.7))
    ax.set_xticks(range(len(cases)), ticks)
    ax.set_ylim(bottom=0)


def volume(stats, tuning):
    cases = ("duty-clear-075-00", "duty-primary-075-35", "duty-secondary-075-35", "duty-secondary-075-50")
    ticks = ("无干扰", "主信道\n35%", "次信道\n35%", "次信道\n50%")
    fig, axes = plt.subplots(1, 2, figsize=(12.3, 5.0), layout="constrained")
    for ax, (key, name) in zip(axes, (("goodput_mbps", "成功吞吐量（Mb/s）"), ("backlog_window", "窗末未交付积压（包）"))):
        bars(ax, stats, cases, ticks, shown_policies(tuning), labels(tuning), key)
        ax.set_ylabel(name)
    fig.suptitle("75 Mb/s 高负载下的交付量与积压", fontweight="bold")
    legend(fig, axes[0])
    return fig


def priorities(stats, tuning):
    cases = ("duty-primary-075-35", "duty-secondary-075-35", "joint-2sfu-continued", "joint-4sfu-continued")
    ticks = ("主信道 35%\n单 AP", "次信道 35%\n单 AP", "动态干扰\n2 SFU", "动态干扰\n4 SFU")
    fig, axes = plt.subplots(2, 2, figsize=(12.7, 7.8), layout="constrained")
    for i, ac in enumerate(("VO", "VI")):
        for j, (metric, name) in enumerate((("on_time_pct", "准时交付率（%）"), ("p99_ms", "端到端 P99 时延（ms）"))):
            ax = axes[i, j]
            bars(ax, stats, cases, ticks, shown_policies(tuning), labels(tuning), metric, ac)
            ax.set(ylabel=name, title=ac)
            if metric == "on_time_pct":
                ax.set_ylim(top=105)
    fig.suptitle("代表性静态和动态干扰下的 VO/VI 交付质量", fontweight="bold")
    legend(fig, axes[0, 0])
    return fig


def timeline(rows, tuning):
    from matplotlib.patches import Patch

    mode_color = {"LCM": COLORS[LCM], "HCM": COLORS[HCM], "SWITCH": "#41364d"}
    fig, axes = plt.subplots(2, 1, figsize=(13.7, 8.4), layout="constrained", sharex=True)
    edge = [(s.start_us / 1000, s.end_us / 1000) for s in JOINT_STAGES]
    start = [0, edge[0][0], edge[1][0], edge[2][0], edge[2][1], edge[3][0]]
    stop = [*start[1:], WINDOW_US / 1000]
    rf_labels = ("无干扰", "次信道中 20%", "次信道强 35%", "主信道强 35%", "无干扰", "次信道强 35%")
    names = labels(tuning)
    for ax, sfus in zip(axes, (2, 4)):
        scenario = f"joint-{sfus}sfu-continued"
        lanes = [(p, "1", names[p] + " · AP 1") for p in shown_policies(tuning)]
        lanes.extend((E3, str(sfu), f"ECQ-SDPS E3 · AP {sfu}") for sfu in range(2, sfus + 1))
        for i, (a, b, text) in enumerate(zip(start, stop, rf_labels)):
            ax.axvspan(a, b, color="#c7d4e5" if i in (1, 3, 5) else "#f1f3f5", alpha=.43)
            ax.text((a + b) / 2, len(lanes) + .04, text, ha="center", va="bottom", color="#385775", fontsize=9)
        for lane, (policy, sfu, _) in enumerate(reversed(lanes)):
            for r in rows:
                if (r["scenario"], r["policy"], r["sfu_id"]) != (scenario, policy, sfu):
                    continue
                left, right = int(r["start_ns"]) / 1e6, int(r["end_ns"]) / 1e6
                ax.broken_barh([(left, right - left)], (lane - .28, .56), facecolors=mode_color[r["mode"]], edgecolors="none")
                if r["mode"] == "SWITCH":
                    # Tens of microseconds are narrower than one pixel on the 500 ms view.
                    ax.vlines(left, lane - .31, lane + .31, color=mode_color["SWITCH"], linewidth=.7)
        ax.set_yticks(range(len(lanes)), [label for _, _, label in reversed(lanes)])
        for tick, (policy, _, _) in zip(ax.get_yticklabels(), reversed(lanes)):
            tick.set_color(COLORS[policy])
        ax.set(title=f"{sfus} SFU，每台 2 STA，双向 55 Mb/s/AP", xlim=(0, WINDOW_US / 1000), ylim=(-.55, len(lanes) + .65))
        ax.grid(False, axis="y")
    axes[-1].set_xlabel("观察窗内时间（ms）")
    fig.legend(handles=[Patch(color=color, label=mode if mode != "SWITCH" else "切换起点") for mode, color in mode_color.items()],
               loc="outside lower center", ncols=3, frameon=False)
    fig.suptitle(f"动态干扰下的实际工作模式 · 配对种子 {FORMAL_SEEDS[0]}", fontweight="bold")
    return fig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=OUT, help="E5 experiment directory")
    parser.add_argument("--font", type=Path)
    args = parser.parse_args()
    font_properties, font = setup_font(resolve_font(args.font))
    plt.rcParams.update({"svg.hashsalt": "e5-interference", "axes.grid.axis": "y", "figure.titlesize": 15})
    cross = args.data / "01-crossover"
    figures = []
    if (cross / "crossings.csv").is_file():
        figures.append(("01-power-crossover", crossover(read_csv(cross / "curve-points.csv"), read_csv(cross / "crossings.csv"))))
    if (args.data / "02-duty/paired.csv").is_file():
        tuning = frozen_tuning(args.data / "threshold-calibration.csv")
        main_groups = ("02-duty", "03-intensity", "04-joint")
        index = summary_index([r for group in main_groups for r in read_csv(args.data / group / "summary.csv")])
        cohort = pair_index(read_csv(args.data / "02-duty/paired.csv"))
        figures.extend((
            ("02-duty-savings", duty(cohort, tuning)),
            ("03-intensity-energy", intensity(index, read_csv(args.data / "interference-levels.csv"), tuning)),
            ("04-throughput-backlog", volume(index, tuning)),
            ("05-priority-qos", priorities(index, tuning)),
            ("06-actual-mode-timeline", timeline(read_csv(args.data / "04-joint/actual-modes.csv"), tuning)),
        ))
    if not figures:
        parser.error(f"No E5 result tables to plot in {args.data}")
    folder = args.data / "figures"
    folder.mkdir(parents=True, exist_ok=True)
    for name, fig in figures:
        save(fig, name, folder, font_properties, font)


if __name__ == "__main__":
    main()
