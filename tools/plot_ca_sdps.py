"""根据 CA-SDPS 四组实验 CSV 数据直接绘制三大核心评价指标学术图表（PNG 320 DPI + SVG）。"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path
from statistics import mean

import matplotlib

matplotlib.use("Agg")
from matplotlib import font_manager, ft2font, pyplot as plt
from matplotlib.text import Text

from pon_experiment_io import ROOT

DATA_DIR = ROOT / "results/ca-sdps"

# 配色与中文图例映射
POLICY_COLORS = {
    "always-lcm": "#5c6b73",
    "always-hcm": "#8d99ae",
    "fixed-threshold": "#d95f02",
    "hysteresis": "#e6ab02",
    "ca-sdps": "#0072b2",
    "ca-no-channel": "#cc79a7",
    "ca-no-capacity": "#d55e00",
    "ca-no-residency": "#009e73",
}

POLICY_ZH = {
    "always-lcm": "Always-LCM",
    "always-hcm": "Always-HCM",
    "fixed-threshold": "固定单门限 (31M)",
    "hysteresis": "双门限滞回 (21/33M)",
    "ca-sdps": "CA-SDPS（本文）",
    "ca-no-channel": "去掉信道感知 (-Channel)",
    "ca-no-capacity": "去掉容量兜底 (-Capacity)",
    "ca-no-residency": "去掉回本驻留 (-Residency)",
}

RF_COLORS = {
    "clear": "#2b2d42",
    "primary": "#e76f51",
    "wide": "#8d99ae",
    "secondary": "#0072b2",
    "secondary-per": "#c1121f",
}

RF_SHORT_ZH = {
    "clear": "无干扰",
    "primary": "主信道CCA (35%)",
    "wide": "宽带CCA (35%)",
    "secondary": "次信道CCA (35%)",
    "secondary-per": "次信道隐蔽误包",
}


def resolve_font(explicit: Path | None) -> Path:
    candidates = (
        explicit,
        Path("C:/Windows/Fonts/msyh.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    )
    for p in candidates:
        if p is not None and p.is_file():
            return p
    raise FileNotFoundError("未找到中文字体文件（如 C:/Windows/Fonts/msyh.ttc）")


def setup_font(path: Path):
    font_manager.fontManager.addfont(str(path))
    prop = font_manager.FontProperties(fname=str(path))
    plt.rcParams.update({
        "font.family": [prop.get_name()],
        "axes.unicode_minus": False,
        "svg.fonttype": "path",
        "svg.hashsalt": "fttr-ca-sdps",
        "savefig.facecolor": "white",
        "font.size": 10,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "axes.axisbelow": True,
        "grid.alpha": 0.22,
    })
    return prop, ft2font.FT2Font(str(path))


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def save_figure(fig, name: str, out_dir: Path, prop, font):
    for node in fig.findobj(Text):
        txt = node.get_text()
        if not txt:
            continue
        for ch in txt:
            if ord(ch) > 127 and not font.get_char_index(ord(ch)):
                raise ValueError(f"字体缺少字符 {ch!r}（文本：{txt!r}）")
        sz, wt = node.get_fontsize(), node.get_fontweight()
        node.set_fontproperties(prop)
        node.set_fontsize(sz)
        node.set_fontweight(wt)
    fig.savefig(out_dir / f"{name}.png", dpi=320, metadata={"Software": "FTTR CA-SDPS"})
    fig.savefig(out_dir / f"{name}.svg", metadata={"Date": None})
    plt.close(fig)


def draw_fig1_crossover(s1_seeds: list[dict[str, str]], crossings: list[dict[str, str]]):
    """图 1：静态功率–吞吐交叉漂移与时延饱和特性（对标文献 [1] Fig. 2）。"""
    fig, axes = plt.subplots(1, 3, figsize=(15.2, 4.7), layout="constrained")
    ax_diff, ax_delay, ax_bar = axes

    rf_order = ("clear", "primary", "secondary", "secondary-per")
    cross_map = {r["rf"]: r for r in crossings}

    # 子图 A：ΔP = P_HCM - P_LCM 随吞吐变化曲线（零线交点即功率交叉点 G*）
    ax_diff.axhline(0.0, color="#333333", linestyle="--", linewidth=1.1)
    for rf in rf_order:
        sub = [r for r in s1_seeds if r["rf"] == rf]
        loads = sorted({int(r["configured_load_mbps"]) for r in sub})
        lcm_pts, hcm_pts = [], []
        for ld in loads:
            l_cells = [r for r in sub if r["policy"] == "always-lcm" and int(r["configured_load_mbps"]) == ld]
            h_cells = [r for r in sub if r["policy"] == "always-hcm" and int(r["configured_load_mbps"]) == ld]
            if l_cells and h_cells:
                gl = mean(float(x["goodput_mbps"]) for x in l_cells)
                gh = mean(float(x["goodput_mbps"]) for x in h_cells)
                # 仅在两模式均未严重饱和截流的共同吞吐区间绘制等吞吐差值
                if abs(gl - gh) <= max(1.5, 0.06 * ld):
                    pl = mean(float(x["power_w_per_ap"]) for x in l_cells)
                    ph = mean(float(x["power_w_per_ap"]) for x in h_cells)
                    lcm_pts.append((0.5 * (gl + gh), ph - pl))
        if lcm_pts:
            xs, ys = zip(*lcm_pts)
            ax_diff.plot(xs, ys, marker="o", markersize=4, linewidth=1.8,
                         color=RF_COLORS[rf], label=RF_SHORT_ZH[rf])
        c_row = cross_map.get(rf)
        if c_row and c_row["crossover_mbps"] != "":
            cx = float(c_row["crossover_mbps"])
            ax_diff.scatter([cx], [0.0], color=RF_COLORS[rf], s=55, zorder=6, edgecolor="white", linewidth=1.0)

    ax_diff.axvline(31.0, color="#d95f02", linestyle=":", linewidth=1.3, label="固定门限 (31 Mb/s)")
    ax_diff.set_title("(a) 两档稳态平均功率差 P_HCM - P_LCM", fontweight="bold")
    ax_diff.set_xlabel("有效成功吞吐量 Goodput（Mb/s）")
    ax_diff.set_ylabel("平均功率差 P_HCM - P_LCM（W）")
    ax_diff.legend(loc="upper right", fontsize=8.5, frameon=True)

    # 子图 B：平均端到端报文时延随成功吞吐量变化（展示慢档饱和截流点移动与次信道误包时延）
    for rf in ("clear", "primary", "secondary-per"):
        sub = [r for r in s1_seeds if r["rf"] == rf]
        loads = sorted({int(r["configured_load_mbps"]) for r in sub})
        for pol, ls, tag in (("always-lcm", "-", "LCM"), ("always-hcm", "--", "HCM")):
            pts = []
            for ld in loads:
                cells = [r for r in sub if r["policy"] == pol and int(r["configured_load_mbps"]) == ld]
                if cells:
                    pts.append((mean(float(x["goodput_mbps"]) for x in cells),
                                mean(float(x["mean_delay_ms"]) for x in cells)))
            if pts:
                xs, ys = zip(*sorted(pts))
                ax_delay.plot(xs, ys, linestyle=ls, linewidth=1.7, color=RF_COLORS[rf],
                              label=f"{RF_SHORT_ZH[rf]}-{tag}")
    ax_delay.set_yscale("log")
    ax_delay.set_title("(b) 端到端平均时延–吞吐饱和曲线", fontweight="bold")
    ax_delay.set_xlabel("有效成功吞吐量 Goodput（Mb/s）")
    ax_delay.set_ylabel("端到端平均报文时延（ms，对数坐标）")
    ax_delay.legend(loc="upper left", fontsize=8, ncols=2, frameon=True)

    # 子图 C：各干扰条件下实测能耗交叉点 G*（含 95% Bootstrap CI）
    bar_rfs = [r for r in crossings if r["crossover_mbps"] != ""]
    labels = [RF_SHORT_ZH.get(r["rf"], r["rf"]) for r in bar_rfs]
    vals = [float(r["crossover_mbps"]) for r in bar_rfs]
    err_lo = [v - float(r["bootstrap_ci95_low"]) if r["bootstrap_ci95_low"] != "" else 0.0 for v, r in zip(vals, bar_rfs)]
    err_hi = [float(r["bootstrap_ci95_high"]) - v if r["bootstrap_ci95_high"] != "" else 0.0 for v, r in zip(vals, bar_rfs)]
    colors = [RF_COLORS.get(r["rf"], "#0072b2") for r in bar_rfs]

    ypos = list(range(len(bar_rfs)))
    ax_bar.barh(ypos, vals, xerr=[err_lo, err_hi], height=0.52, color=colors, alpha=0.9, capsize=4)
    for y, v in zip(ypos, vals):
        ax_bar.text(v + 0.8, y, f"{v:.2f} Mb/s", va="center", fontsize=9, fontweight="bold")
    ax_bar.axvline(vals[0], color="#2b2d42", linestyle="--", linewidth=1.0, alpha=0.6)
    ax_bar.set_yticks(ypos, labels)
    ax_bar.invert_yaxis()
    ax_bar.set_xlim(0, max(vals) * 1.25)
    ax_bar.set_title("(c) 实测静态能耗交叉点 G* 双向漂移", fontweight="bold")
    ax_bar.set_xlabel("能耗交叉点吞吐率 G*（Mb/s）")

    fig.suptitle("实验一：无线信道干扰驱动的 AP 静态能耗交叉点双向漂移实证", fontsize=14, fontweight="bold")
    return fig


def draw_fig2_interference(summary: list[dict[str, str]]):
    """图 2：实验二干扰占空比与隐蔽次信道误包下的三大核心指标对比。"""
    fig, axes = plt.subplots(2, 3, figsize=(15.2, 8.2), layout="constrained")
    pols = ("always-lcm", "always-hcm", "fixed-threshold", "hysteresis", "ca-sdps")

    # 第一行：24 Mb/s（交叉点左移敏感区）下次信道强 CCA 占空比 0% -> 50% 演化曲线
    duties = (0, 10, 20, 35, 50)
    top_specs = (
        ("complete_energy_j_mean", "complete_energy_j_ci95", "完整结算总能耗 E_complete（J）", "(a) 24 Mb/s 次信道干扰：完整总能耗"),
        ("goodput_mbps_mean", "goodput_mbps_ci95", "有效成功吞吐量 Goodput（Mb/s）", "(b) 24 Mb/s 次信道干扰：有效吞吐量"),
        ("mean_delay_ms_mean", "mean_delay_ms_ci95", "端到端平均报文时延（ms）", "(c) 24 Mb/s 次信道干扰：平均报文时延"),
    )
    for ax, (field, ci_field, ylabel, title) in zip(axes[0], top_specs):
        for pol in pols:
            xs, ys, cis = [], [], []
            for d in duties:
                scen = "duty-clear-024-00" if d == 0 else f"duty-secondary-024-{d:02d}"
                match = [r for r in summary if r["scenario"] == scen and r["policy"] == pol]
                if match:
                    xs.append(d)
                    ys.append(float(match[0][field]))
                    cis.append(float(match[0][ci_field]))
            if xs:
                lw = 2.4 if pol == "ca-sdps" else 1.5
                ls = "-" if pol in ("ca-sdps", "fixed-threshold", "hysteresis") else "--"
                ax.errorbar(xs, ys, yerr=cis, marker="o", markersize=4.5, linewidth=lw, linestyle=ls,
                            capsize=3, color=POLICY_COLORS[pol], label=POLICY_ZH[pol])
        ax.set_xticks(duties, [f"{d}%" for d in duties])
        ax.set_xlabel("次信道强干扰占空比")
        ax.set_ylabel(ylabel)
        ax.set_title(title, fontweight="bold")

    # 第二行：五种典型负载与干扰体制（轻载15M / 次CCA 24M / 次隐蔽误包38M / 次隐蔽误包45M / 主CCA过载75M）分组柱状对比
    cases = (
        ("duty-secondary-015-35", "15M\n次CCA"),
        ("duty-secondary-024-35", "24M\n次CCA"),
        ("hidden-sec-per-038-strong", "38M\n次误包"),
        ("hidden-sec-per-045-strong", "45M\n次误包"),
        ("duty-primary-075-35", "75M\n主CCA"),
    )
    compare_pols = ("fixed-threshold", "hysteresis", "always-lcm", "always-hcm", "ca-sdps")
    bot_specs = (
        ("complete_energy_j_mean", "complete_energy_j_ci95", "完整结算总能耗 E_complete（J）", "(d) 典型负载与隐蔽误包：完整总能耗"),
        ("goodput_mbps_mean", "goodput_mbps_ci95", "有效成功吞吐量 Goodput（Mb/s）", "(e) 典型负载与隐蔽误包：有效吞吐量"),
        ("mean_delay_ms_mean", "mean_delay_ms_ci95", "端到端平均报文时延（ms）", "(f) 典型负载与隐蔽误包：平均报文时延"),
    )
    width = 0.15
    for ax, (field, ci_field, ylabel, title) in zip(axes[1], bot_specs):
        for idx, pol in enumerate(compare_pols):
            offset = (idx - (len(compare_pols) - 1) / 2) * width
            xs, ys, cis = [], [], []
            for c_idx, (scen, _) in enumerate(cases):
                match = [r for r in summary if r["scenario"] == scen and r["policy"] == pol]
                if match:
                    xs.append(c_idx + offset)
                    ys.append(float(match[0][field]))
                    cis.append(float(match[0][ci_field]))
            ax.bar(xs, ys, yerr=cis, width=width * 0.92, color=POLICY_COLORS[pol],
                   edgecolor="white", capsize=2.5, label=POLICY_ZH[pol])
        ax.set_xticks(range(len(cases)), [lbl for _, lbl in cases], fontsize=9)
        ax.set_ylabel(ylabel)
        ax.set_title(title, fontweight="bold")
        if field == "mean_delay_ms_mean":
            ax.set_yscale("log")
            ax.set_ylabel("端到端平均报文时延（ms，对数）")

    axes[0][1].legend(loc="upper center", bbox_to_anchor=(0.5, 1.24), ncols=5, frameon=False, fontsize=9.5)
    fig.suptitle("实验二：不同干扰频段、占空比与隐蔽次信道误包下的三大核心指标对比", fontsize=14, fontweight="bold")
    return fig


def draw_fig3_ablation(summary: list[dict[str, str]]):
    """图 3：实验三动态波动流量与三模块正交消融实验（三大核心指标）。"""
    fig, axes = plt.subplots(1, 3, figsize=(15.4, 5.0), layout="constrained")
    scenarios = (
        ("dyn-step-sec-cca", "阶梯流\n次CCA 35%"),
        ("dyn-step-sec-per", "阶梯流\n次隐蔽误包"),
        ("dyn-overload-pri-cca", "过载阶梯流\n主CCA 35%"),
        ("dyn-jitter-crossover", "交叉边缘\n高频振荡流"),
    )
    pols = ("fixed-threshold", "hysteresis", "ca-no-channel", "ca-no-capacity", "ca-no-residency", "ca-sdps")
    specs = (
        ("complete_energy_j_mean", "complete_energy_j_ci95", "完整结算总能耗 E_complete（J）", "(a) 完整结算总能耗"),
        ("goodput_mbps_mean", "goodput_mbps_ci95", "有效成功吞吐量 Goodput（Mb/s）", "(b) 有效成功吞吐量"),
        ("mean_delay_ms_mean", "mean_delay_ms_ci95", "端到端平均报文时延（ms，对数）", "(c) 端到端平均报文时延"),
    )
    width = 0.13
    for ax, (field, ci_field, ylabel, title) in zip(axes, specs):
        for idx, pol in enumerate(pols):
            offset = (idx - (len(pols) - 1) / 2) * width
            xs, ys, cis = [], [], []
            for s_idx, (scen, _) in enumerate(scenarios):
                match = [r for r in summary if r["scenario"] == scen and r["policy"] == pol]
                if match:
                    xs.append(s_idx + offset)
                    ys.append(float(match[0][field]))
                    cis.append(float(match[0][ci_field]))
            ax.bar(xs, ys, yerr=cis, width=width * 0.92, color=POLICY_COLORS[pol],
                   edgecolor="white", capsize=2, label=POLICY_ZH[pol])
        ax.set_xticks(range(len(scenarios)), [lbl for _, lbl in scenarios])
        ax.set_ylabel(ylabel)
        ax.set_title(title, fontweight="bold")
        if field == "mean_delay_ms_mean":
            ax.set_yscale("log")

    axes[1].legend(loc="upper center", bbox_to_anchor=(0.5, 1.25), ncols=3, frameon=False, fontsize=9)
    fig.suptitle("实验三：动态波动流量与核心模块正交消融实验（三核心指标）", fontsize=14, fontweight="bold")
    return fig


def draw_fig4_joint(summary: list[dict[str, str]]):
    """图 4：实验四多 SFU FTTR 光无线联合验证（10G/2.5G PON + GIANT DBA）与功率参数敏感性。"""
    fig, axes = plt.subplots(1, 3, figsize=(16.2, 5.2), layout="constrained")
    scenarios = (
        ("joint-2sfu-55-cca", "2SFU-55M\nCCA(12V)"),
        ("joint-4sfu-55-cca", "4SFU-55M\nCCA(12V)"),
        ("joint-2sfu-38-mixed", "2SFU-38M\n复合(12V)"),
        ("joint-4sfu-38-mixed", "4SFU-38M\n复合(12V)"),
        ("b3-joint-2sfu-38-mixed", "2SFU-38M\n复合(B3)"),
        ("b3-hidden-sec-per-038-strong", "1SFU-38M\n误包(B3)"),
    )
    pols = ("always-lcm", "always-hcm", "fixed-threshold", "hysteresis", "ca-sdps")
    specs = (
        ("complete_energy_j_mean", "complete_energy_j_ci95", "全网 AP 完整结算总能耗（J）", "(a) 全网完整结算总能耗"),
        ("goodput_mbps_mean", "goodput_mbps_ci95", "全网有效成功吞吐量（Mb/s）", "(b) 全网双向有效吞吐量"),
        ("mean_delay_ms_mean", "mean_delay_ms_ci95", "端到端平均报文时延（ms，对数）", "(c) 光无线端到端平均时延"),
    )
    width = 0.15
    for ax, (field, ci_field, ylabel, title) in zip(axes, specs):
        for idx, pol in enumerate(pols):
            offset = (idx - (len(pols) - 1) / 2) * width
            xs, ys, cis = [], [], []
            for s_idx, (scen, _) in enumerate(scenarios):
                match = [r for r in summary if r["scenario"] == scen and r["policy"] == pol]
                if match:
                    xs.append(s_idx + offset)
                    ys.append(float(match[0][field]))
                    cis.append(float(match[0][ci_field]))
            ax.bar(xs, ys, yerr=cis, width=width * 0.92, color=POLICY_COLORS[pol],
                   edgecolor="white", capsize=2, label=POLICY_ZH[pol])
        ax.set_xticks(range(len(scenarios)))
        ax.set_xticklabels([lbl for _, lbl in scenarios], fontsize=8.2, rotation=16, ha="right")
        ax.set_ylabel(ylabel)
        ax.set_title(title, fontweight="bold")
        if field == "mean_delay_ms_mean":
            ax.set_yscale("log")

    axes[1].legend(loc="upper center", bbox_to_anchor=(0.5, 1.23), ncols=5, frameon=False, fontsize=9.5)
    fig.suptitle("实验四：多 SFU FTTR 光无线联合验证与射频功率参数敏感性分析", fontsize=14, fontweight="bold")
    return fig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA_DIR)
    parser.add_argument("--font", type=Path)
    args = parser.parse_args()

    prop, font = setup_font(resolve_font(args.font))
    figures = []
    crossing_table = args.data / "suite1-crossings.csv"
    if crossing_table.is_file():
        seeds = read_csv(args.data / "suite1-crossover-seeds.csv")
        figures.append(("01-static-crossover-drift", draw_fig1_crossover(seeds, read_csv(crossing_table))))
    summary_table = args.data / "ca-sdps-summary.csv"
    if summary_table.is_file():
        summary = read_csv(summary_table)
        suites = {row["suite"] for row in summary}
        for suite, name, draw in (
            ("02-interference", "02-interference-three-metrics", draw_fig2_interference),
            ("03-ablation", "03-dynamic-and-ablation", draw_fig3_ablation),
            ("04-joint", "04-fttr-joint-and-sensitivity", draw_fig4_joint),
        ):
            if suite in suites:
                figures.append((name, draw(summary)))
    if not figures:
        parser.error(f"No CA-SDPS result tables to plot in {args.data}")
    fig_dir = args.data / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    for name, fig in figures:
        save_figure(fig, name, fig_dir, prop, font)
        print(f"Saved {fig_dir / name}.png and .svg")


if __name__ == "__main__":
    main()
