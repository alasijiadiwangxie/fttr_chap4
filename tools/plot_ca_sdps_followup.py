"""Draw the CA-SDPS follow-up figures from their verified CSV tables."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.ticker import FuncFormatter, LogLocator, MultipleLocator

from ca_sdps_design import CA_NO_CAPACITY, CA_SDPS, FIXED, HCM, HYST, LCM, MAIN_POLICIES
from plot_ca_sdps import POLICY_COLORS, POLICY_ZH, RF_SHORT_ZH, read_csv, resolve_font, save_figure, setup_font
from pon_experiment_io import require


MODE_STYLES = {
    LCM: dict(marker="o", linestyle="-", linewidth=1.9, markersize=5.8, markerfacecolor="none"),
    HCM: dict(marker="s", linestyle="-", linewidth=2.1, markersize=5.8, markerfacecolor="none"),
    FIXED: dict(marker="D", linestyle=(0, (5.5, 2.0, 1.1, 2.0)), linewidth=1.15, markersize=3.7,
                markeredgecolor="#222222", markeredgewidth=0.55, zorder=3),
    HYST: dict(marker="^", linestyle=(0, (1.2, 2.9)), linewidth=1.2, markersize=5.0,
               markerfacecolor="none", zorder=4),
    CA_SDPS: dict(marker="v", linestyle=(0, (3.0, 2.6)), linewidth=1.1, markersize=3.8,
                  markeredgecolor="#222222", markeredgewidth=0.55, zorder=5),
    CA_NO_CAPACITY: dict(marker="o", linestyle="-", linewidth=1.85, markersize=5.8, markerfacecolor="none"),
}
TIMELINE_METRICS = (
    ("hcm_pct_mean", "HCM驻留", "HCM 驻留时间占比 (%)"),
    ("ap_queue_packets_end_mean", "AP队列", "AP 下行队列 (包)"),
    ("goodput_mbps_mean", "有效吞吐", "有效吞吐量 (Mb/s)"),
    ("mean_delay_ms_mean", "端到端时延", "平均端到端时延 (ms)"),
)


def time_series(folder, experiment, prop, font):
    if experiment == "recovery":
        scenario, policies, transitions = "recovery-38", MAIN_POLICIES, (150, 350)
        shaded = ((0, 150), (350, 500))
        metrics = TIMELINE_METRICS
    else:
        scenario, policies, transitions = "capacity-mixed-60", (CA_NO_CAPACITY, CA_SDPS), (150,)
        shaded = ((150, 500),)
        metrics = TIMELINE_METRICS[:2]
    data = [r for r in read_csv(folder / "csv/timeline-25ms-summary.csv") if r["scenario"] == scenario]
    by_point = {(float(r["end_ms"]), r["policy"]): r for r in data}
    xticks = list(range(25, 501, 25))
    require(len(data) == len(by_point) and set(by_point) == {(t, p) for t in xticks for p in policies},
            f"Time-grid or policy mismatch for {scenario}")
    for metric, name, ylabel in metrics:
        fig, ax = plt.subplots(figsize=(6.65, 2.6), layout="constrained")
        for lo, hi in shaded:
            ax.axvspan(lo, hi, color="#F2F2F2", zorder=0, linewidth=0)
        for boundary in transitions:
            ax.axvline(boundary, color="#777777", linewidth=0.8, linestyle=(0, (2, 3)), zorder=1)
        for policy in policies:
            y = [float(by_point[t, policy][metric]) for t in xticks]
            ax.plot(xticks, y, label=POLICY_ZH[policy], color=POLICY_COLORS[policy], **MODE_STYLES[policy])
        if metric == "mean_delay_ms_mean":
            ax.set_yscale("log", base=10)
            ax.yaxis.set_major_locator(LogLocator(base=10, subs=(1.0,)))
            ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
        elif metric == "hcm_pct_mean":
            ax.set_ylim(-6, 106)
            ax.set_yticks(range(0, 101, 20))
        elif metric == "ap_queue_packets_end_mean":
            ax.set_ylim(bottom=-max(0.6, ax.get_ylim()[1] * 0.036))
        else:
            ax.yaxis.set_major_locator(MultipleLocator(10))
        ax.set_xticks(xticks)
        ax.set_xlim(0, 508)
        ax.minorticks_off()
        ax.set_xlabel("窗口终点 (ms)")
        ax.set_ylabel(ylabel)
        fig.legend(loc="outside upper center", ncols=3 if len(policies) > 2 else 2,
                   handlelength=3.0, numpoints=1)
        save_figure(fig, name, folder / "figure", prop, font, dpi=None)


def cca_figures(folder, prop, font):
    shifts = {r["rf"]: r for r in read_csv(folder / "csv/paired-cca-shifts.csv")}
    styles = {
        "primary": dict(color="#0A6976", marker="o", linestyle="-", linewidth=2.3,
                        markersize=6.3, markerfacecolor="none", zorder=2),
        "wide": dict(color="#CF6D2B", marker="D", linestyle=(0, (3, 2.6)), linewidth=1.08,
                     markersize=3.7, markeredgecolor="#222222", markeredgewidth=0.55, zorder=3),
        "secondary": dict(color="#783E9E", marker="^", linestyle=(0, (6, 2, 1, 2)), linewidth=1.55),
    }
    fig, ax = plt.subplots(figsize=(4.35, 2.7), layout="constrained")
    for rf, style in styles.items():
        values = [float(shifts[rf][k]) if shifts[rf][k] else float("nan")
                  for k in ("off_shift_mbps", "ampdu8_shift_mbps")]
        ax.plot((0, 1), values, label=RF_SHORT_ZH[rf], **style)
    ax.axhline(0, color="#777777", linewidth=0.8, linestyle=(0, (2, 3)), zorder=1)
    ax.set_xticks((0, 1), ("关闭", "开启 (上限 8)"))
    ax.set_xlim(-0.15, 1.15)
    ax.set_yticks(range(-10, 1, 2))
    ax.set_ylim(-10.4, 0.5)
    ax.minorticks_off()
    ax.set_xlabel("A-MPDU 设置")
    ax.set_ylabel("交点位移 (Mb/s)")
    fig.legend(loc="outside upper center", ncols=2, handlelength=3.0, numpoints=1)
    save_figure(fig, "CCA交点位移", folder / "figure", prop, font, dpi=None)

    anchor = {(r["config_variant"], r["rf"]): r["dl_mean_mpdus_per_ppdu_mean"]
              for r in read_csv(folder / "csv/anchor-900B-300us.csv") if r["policy"] == HCM}
    fig, ax = plt.subplots(figsize=(4.05, 2.72), layout="constrained")
    for variant, label, style in (
        ("ba24-mpdu8", "开启 A-MPDU", dict(color="#0A6976", marker="o", markerfacecolor="none")),
        ("ack24-ampdu-off", "关闭 A-MPDU", dict(color="#CF6D2B", marker="D", linestyle="--")),
    ):
        ax.plot((0, 35), [float(anchor[variant, rf]) for rf in ("clear", "secondary")], label=label, **style)
    ax.set_xticks((0, 35))
    ax.yaxis.set_major_locator(MultipleLocator(0.25))
    ax.set_ylim(0.88, 2.20)
    ax.minorticks_off()
    ax.set_xlabel("次信道 CCA 占空比 (%)")
    ax.set_ylabel("平均聚合深度 (MPDU/PPDU)")
    fig.legend(loc="outside upper center", ncols=2, handlelength=3.0, numpoints=1)
    save_figure(fig, "900B次信道CCA聚合深度", folder / "figure", prop, font, dpi=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment", choices=("cca", "recovery", "capacity"))
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    prop, font = setup_font(resolve_font(None))
    folder = args.folder
    (folder / "figure").mkdir(exist_ok=True)
    if args.experiment == "cca":
        cca_figures(folder, prop, font)
    else:
        time_series(folder, args.experiment, prop, font)
    manifest = {f.name: sha256(f.read_bytes()).hexdigest() for f in sorted((folder / "figure").glob("*.png"))}
    (folder / "csv/figure-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                                     encoding="utf-8")


if __name__ == "__main__":
    main()
