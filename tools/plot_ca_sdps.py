"""根据 CA-SDPS 实验 CSV 数据直接绘制学术图表（默认输出 PNG 320 DPI）。"""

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


def draw_fig5_paper_crossover(
    p_seeds: list[dict[str, str]],
    p_fits: list[dict[str, str]],
    p_sizes: list[dict[str, str]],
):
    """图 5：仿论文 Fig. 2(a) 功率–吞吐散点线性回归与交点偏移因素拆解。"""
    fig, axes = plt.subplots(2, 2, figsize=(14.8, 9.2), layout="constrained")
    ax_def, ax_ba6 = axes[0]
    ax_size, ax_step = axes[1]

    fit_index = {(r["config_variant"], r["fit_scope"]): r for r in p_fits}
    size_index = {(r["config_variant"], int(r["packet_bytes"])): r for r in p_sizes}

    def plot_fig2a_panel(ax, variant: str, title: str):
        sub = [r for r in p_seeds if r["config_variant"] == variant]
        lcm_pts = [(float(r["goodput_mbps"]), float(r["power_w_per_ap"])) for r in sub if r["policy"] == "always-lcm" and float(r["goodput_mbps"]) <= 82.0]
        hcm_pts = [(float(r["goodput_mbps"]), float(r["power_w_per_ap"])) for r in sub if r["policy"] == "always-hcm" and float(r["goodput_mbps"]) <= 82.0]
        if lcm_pts:
            lx, ly = zip(*lcm_pts)
            ax.scatter(lx, ly, marker="+", s=30, linewidths=1.0, color="#d95f02", alpha=0.75, label="LCM 散点")
        if hcm_pts:
            hx, hy = zip(*hcm_pts)
            ax.scatter(hx, hy, marker="x", s=24, linewidths=1.0, color="#0072b2", alpha=0.75, label="HCM 散点")

        frow = fit_index.get((variant, "all_points")) or fit_index.get((variant, "goodput_le_80"))
        frow_80 = fit_index.get((variant, "goodput_le_80"))
        if frow:
            la, lb = float(frow["lcm_intercept_w"]), float(frow["lcm_slope_w_per_mbps"])
            ha, hb = float(frow["hcm_intercept_w"]), float(frow["hcm_slope_w_per_mbps"])
            l_xmax = min(80.5, float(frow["lcm_max_goodput_mbps"]))
            h_xmax = 80.5
            ax.plot([0.0, l_xmax], [la, la + lb * l_xmax], color="#d95f02", linewidth=2.1,
                    label=f"LCM 回归 (R²={float(frow['lcm_r2']):.2f})")
            ax.plot([0.0, h_xmax], [ha, ha + hb * h_xmax], color="#0072b2", linewidth=2.1,
                    label=f"HCM 回归 (R²={float(frow['hcm_r2']):.2f})")
            if frow["crossover_mbps"] != "":
                cx = float(frow["crossover_mbps"])
                cy = la + lb * cx
                extra = f"（<=80M: {float(frow_80['crossover_mbps']):.2f}）" if frow_80 and frow_80["crossover_mbps"] != "" else ""
                ax.axvline(cx, color="#c1121f", linestyle="--", linewidth=1.2, alpha=0.85)
                ax.scatter([cx], [cy], s=64, color="#c1121f", edgecolor="white", linewidth=1.2, zorder=6,
                           label=f"全样本交点: {cx:.2f} Mb/s{extra}")

        ax.axvline(31.0, color="#5c6b73", linestyle=":", linewidth=1.2, label="论文参考值 (31 Mb/s)")
        ax.set_xlim(0, 82)
        ax.set_ylim(6.8, 12.6)
        ax.set_xlabel("应用层有效吞吐量 Goodput（Mb/s，显示 <=82 Mb/s 区间）")
        ax.set_ylabel("AP 平均功率（W）")
        ax.set_title(title, fontweight="bold")
        ax.legend(loc="upper left", fontsize=8.1, frameon=True)

    plot_fig2a_panel(ax_def, "ba24-mpdu8", "(a) 仿 Fig. 2(a)：100-1500 B 固定间隔（BA 24M, A-MPDU<=8）")
    plot_fig2a_panel(ax_ba6, "ba24-mpdu8-poisson", "(b) 仿 Fig. 2(a)：100-1500 B 泊松到达（BA 24M, A-MPDU<=8）")

    # 子图 (c)：单一包长实测插值交点随包长变化（小包区标注无交点原因）
    variant_styles = (
        ("ba24-mpdu8", "#0072b2", "-", "o", "BA 24M 周期 (<=8)"),
        ("ba24-mpdu8-poisson", "#cc79a7", "-", "P", "BA 24M 泊松 (<=8)"),
        ("ba24-agg64", "#009e73", "--", "s", "BA 24M 周期 (<=64)"),
        ("ba6-mpdu8", "#d95f02", "-", "^", "BA 6M 周期 (<=8)"),
        ("ba6-agg64", "#c1121f", "--", "D", "BA 6M 周期 (<=64)"),
    )
    sizes_sorted = sorted({int(r["packet_bytes"]) for r in p_sizes})
    ax_size.axvspan(80, 420, color="#edf2f4", alpha=0.85, zorder=0)
    ax_size.text(250, 34.5, "100-300 B 小包区\n单包固定前导+确认开销主导\nHCM 全程比 LCM 更费电\n（无功率交叉点）",
                 ha="center", va="center", fontsize=8.4, color="#2b2d42",
                 bbox={"boxstyle": "round,pad=0.35", "facecolor": "white", "edgecolor": "#8d99ae", "alpha": 0.9})
    for vkey, col, ls, mk, lbl in variant_styles:
        xs, ys = [], []
        for sz in sizes_sorted:
            srow = size_index.get((vkey, sz))
            if srow and srow["interp_crossover_mbps"] != "":
                xs.append(sz)
                ys.append(float(srow["interp_crossover_mbps"]))
        if xs:
            ax_size.plot(xs, ys, linestyle=ls, linewidth=1.9, marker=mk, markersize=5.5, color=col, label=lbl)

    ax_size.axhline(31.0, color="#5c6b73", linestyle=":", linewidth=1.2, label="论文合并回归 (31 Mb/s)")
    ax_size.axhline(20.91, color="#2b2d42", linestyle="-.", linewidth=1.1, alpha=0.8, label="E5 1500B 泊松 (20.91 Mb/s)")
    ax_size.set_xticks(sizes_sorted)
    ax_size.set_xlim(60, 1560)
    ax_size.set_ylim(17.5, 57.0)
    ax_size.set_xlabel("应用层载荷包长（Bytes）")
    ax_size.set_ylabel("单包长实测插值交叉点（Mb/s）")
    ax_size.set_title("(c) 单一包长下的实测交叉点（500-1500 B）", fontweight="bold")
    ax_size.legend(loc="upper right", fontsize=7.8, ncols=2, frameon=True)

    # 子图 (d)：从 E5 (20.91 Mb/s) 到论文 ~31 Mb/s 的逐步因素归因对比（使用全样本合并回归）
    bars: list[tuple[str, float, float, float, str]] = []
    e5_row = fit_index.get(("e5-poisson-1500b", "e5_interp_mean"))
    if e5_row and e5_row["crossover_mbps"] != "":
        v = float(e5_row["crossover_mbps"])
        bars.append(("1. E5 基线\n(1500B 泊松, BA 24M, <=8)", v, 0.07, 0.07, "#2b2d42"))
    s1500 = size_index.get(("ba24-mpdu8", 1500))
    if s1500 and s1500["interp_crossover_mbps"] != "":
        v = float(s1500["interp_crossover_mbps"])
        bars.append(("2. 仅改固定包间隔\n(1500B 周期, BA 24M, <=8)", v, 0.0, 0.0, "#5c6b73"))
    for vkey, lbl, col in (
        ("ba24-mpdu8-poisson", "3. 仅改多包长回归\n(100-1500B 泊松, BA 24M, <=8)", "#cc79a7"),
        ("ba24-mpdu8", "4. 多包长 + 固定间隔\n(100-1500B 周期, BA 24M, <=8)", "#0072b2"),
        ("ba24-agg64", "5. 放宽聚合上限\n(100-1500B 周期, BA 24M, <=64)", "#009e73"),
        ("ba6-mpdu8", "6. 放慢确认帧速率\n(100-1500B 周期, BA 6M, <=8)", "#d95f02"),
        ("ba6-agg64", "7. 慢确认 + 宽聚合\n(100-1500B 周期, BA 6M, <=64)", "#c1121f"),
    ):
        fr = fit_index.get((vkey, "all_points"))
        if fr and fr["crossover_mbps"] != "":
            v = float(fr["crossover_mbps"])
            lo = v - float(fr["bootstrap_ci95_low"]) if fr["bootstrap_ci95_low"] != "" else 0.0
            hi = float(fr["bootstrap_ci95_high"]) - v if fr["bootstrap_ci95_high"] != "" else 0.0
            bars.append((lbl, v, max(0.0, lo), max(0.0, hi), col))

    ypos = list(range(len(bars)))
    vals = [b[1] for b in bars]
    err_lo = [b[2] for b in bars]
    err_hi = [b[3] for b in bars]
    b_cols = [b[4] for b in bars]
    ax_step.barh(ypos, vals, xerr=[err_lo, err_hi], height=0.56, color=b_cols, alpha=0.9, capsize=3.5)
    for y, v, hi in zip(ypos, vals, err_hi):
        ax_step.text(v + hi + 0.55, y, f"{v:.2f} Mb/s", va="center", fontsize=8.8, fontweight="bold")
    ax_step.axvline(31.0, color="#5c6b73", linestyle=":", linewidth=1.3)
    ax_step.set_yticks(ypos, [b[0] for b in bars], fontsize=8.4)
    ax_step.invert_yaxis()
    max_right = max(v + hi for v, hi in zip(vals, err_hi))
    ax_step.set_xlim(0, max(max_right, 34.0) * 1.18)
    ax_step.set_xlabel("实测 / 回归功率交叉点 G*（Mb/s，误差棒为 95% Bootstrap CI）")
    ax_step.set_title("(d) 从 20.91 Mb/s 到 31 Mb/s 附近的逐步归因拆解", fontweight="bold")

    fig.suptitle("论文 Fig. 2(a) 静态功率交叉复现与场景差异归因（HE SU 500 ms 实测）", fontsize=14, fontweight="bold")
    return fig


def draw_fig6_joint_ac_tcont(ac_summary: list[dict[str, str]]):
    """图 6：FTTR 光无线联合场景下 VO/VI/BE/BK 四类业务与光侧 T-CONT 1–4 端到端时延拆解。"""
    fig, axes = plt.subplots(2, 2, figsize=(15.0, 9.0), layout="constrained")
    ax_mix, ax_cca = axes[0]
    ax_ul, ax_dir = axes[1]

    acs = ("VO", "VI", "BE", "BK")
    xlabels = [f"{ac}\n(T-CONT {i})" for i, ac in enumerate(acs, 1)]
    pols = ("always-lcm", "always-hcm", "fixed-threshold", "hysteresis", "ca-sdps")
    idx_map = {(r["scenario"], r["policy"], r["direction"], r["ac"]): r for r in ac_summary}

    def plot_both_bars(ax, scen: str, title: str, show_legend: bool):
        width = 0.15
        for p_i, pol in enumerate(pols):
            offset = (p_i - (len(pols) - 1) / 2) * width
            xs, ys, cis = [], [], []
            for a_i, ac in enumerate(acs):
                row = idx_map.get((scen, pol, "BOTH", ac))
                if row:
                    xs.append(a_i + offset)
                    ys.append(float(row["mean_e2e_delay_ms_mean"]))
                    cis.append(float(row["mean_e2e_delay_ms_ci95"]))
            if xs:
                ax.bar(xs, ys, yerr=cis, width=width * 0.92, color=POLICY_COLORS[pol],
                       edgecolor="white", capsize=2.5, label=POLICY_ZH[pol])
        ax.set_yscale("log")
        ax.set_xticks(range(len(acs)), xlabels)
        ax.set_ylabel("双向端到端平均时延（ms，对数坐标）")
        ax.set_title(title, fontweight="bold")
        if show_legend:
            ax.legend(loc="upper left", fontsize=8.4, ncols=2, frameon=True)

    plot_both_bars(ax_mix, "joint-4sfu-38-mixed", "(a) 4-SFU 五阶段复合干扰（38M/AP）：四类业务双向端到端时延", True)
    plot_both_bars(ax_cca, "joint-4sfu-55-cca", "(b) 4-SFU 五阶段强 CCA 干扰（55M/AP）：四类业务双向端到端时延", False)

    # 子图 (c)：上行 UL 时延拆解为“无线 EDCA 段（实色）”+“光侧 T-CONT 1–4 DBA 段（斜纹叠加）”
    ul_pols = ("always-lcm", "fixed-threshold", "hysteresis", "ca-sdps")
    width_ul = 0.18
    for p_i, pol in enumerate(ul_pols):
        offset = (p_i - (len(ul_pols) - 1) / 2) * width_ul
        xs, w_ys, o_ys, e_cis = [], [], [], []
        for a_i, ac in enumerate(acs):
            row = idx_map.get(("joint-4sfu-38-mixed", pol, "UL", ac))
            if row:
                xs.append(a_i + offset)
                w_ys.append(float(row["mean_wireless_delay_ms_mean"]))
                o_ys.append(float(row["mean_optical_delay_ms_mean"]))
                e_cis.append(float(row["mean_e2e_delay_ms_ci95"]))
        if xs:
            ax_ul.bar(xs, w_ys, width=width_ul * 0.92, color=POLICY_COLORS[pol], edgecolor="white",
                      label=f"{POLICY_ZH[pol]} (无线段)")
            ax_ul.bar(xs, o_ys, bottom=w_ys, yerr=e_cis, width=width_ul * 0.92,
                      color=POLICY_COLORS[pol], alpha=0.38, hatch="//", edgecolor="white", capsize=2.5,
                      label="光侧 T-CONT DBA 段 (斜纹叠加)" if p_i == len(ul_pols) - 1 else None)
    ax_ul.set_xticks(range(len(acs)), xlabels)
    ax_ul.set_ylabel("上行平均时延线性拆解（ms，实色=无线 + 斜纹=光侧 DBA）")
    ax_ul.set_title("(c) 4-SFU 复合干扰上行：无线 EDCA 与光侧 T-CONT 1-4 时延拆解", fontweight="bold")
    ax_ul.legend(loc="upper left", fontsize=8.0, ncols=2, frameon=True)

    # 子图 (d)：下行 DL vs 上行 UL (T-CONT 1–4) 分向端到端时延对比
    dir_pols = ("fixed-threshold", "hysteresis", "ca-sdps")
    for pol in dir_pols:
        for d_key, ls, mk, d_lbl in (("DL", "-", "o", "下行 DL"), ("UL", "--", "^", "上行 UL (T-CONT)")):
            xs, ys, cis = [], [], []
            for a_i, ac in enumerate(acs):
                row = idx_map.get(("joint-4sfu-38-mixed", pol, d_key, ac))
                if row:
                    xs.append(a_i)
                    ys.append(float(row["mean_e2e_delay_ms_mean"]))
                    cis.append(float(row["mean_e2e_delay_ms_ci95"]))
            if xs:
                ax_dir.errorbar(xs, ys, yerr=cis, linestyle=ls, marker=mk, markersize=5.5, linewidth=2.0,
                                capsize=3, color=POLICY_COLORS[pol], label=f"{POLICY_ZH[pol]} - {d_lbl}")
    ax_dir.set_yscale("log")
    ax_dir.set_xticks(range(len(acs)), xlabels)
    ax_dir.set_ylabel("分向端到端平均时延（ms，对数坐标）")
    ax_dir.set_title("(d) 4-SFU 复合干扰：下行 DL 与上行 UL 分向时延对比", fontweight="bold")
    ax_dir.legend(loc="upper left", fontsize=8.0, ncols=2, frameon=True)

    fig.suptitle("FTTR 光无线联合场景：VO/VI/BE/BK 四类业务与光侧 T-CONT 1-4 端到端时延评估", fontsize=14, fontweight="bold")
    return fig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA_DIR)
    parser.add_argument("--font", type=Path)
    args = parser.parse_args()

    prop, font = setup_font(resolve_font(args.font))
    data = args.data / "csv"
    figures = []
    crossing_table = data / "suite1-crossings.csv"
    if crossing_table.is_file():
        seeds = read_csv(data / "suite1-crossover-seeds.csv")
        figures.append(("01-static-crossover-drift", draw_fig1_crossover(seeds, read_csv(crossing_table))))
    summary_table = data / "ca-sdps-summary.csv"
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
    paper_fit_table = data / "paper-crossover-fits.csv"
    if paper_fit_table.is_file():
        p_seeds = read_csv(data / "paper-crossover-seeds.csv")
        p_fits = read_csv(paper_fit_table)
        p_sizes = read_csv(data / "paper-crossover-by-size.csv")
        figures.append(("05-paper-crossover-replication", draw_fig5_paper_crossover(p_seeds, p_fits, p_sizes)))
    joint_ac_table = data / "joint-ac-tcont-summary.csv"
    if joint_ac_table.is_file():
        figures.append(("06-joint-ac-tcont-delays", draw_fig6_joint_ac_tcont(read_csv(joint_ac_table))))
    if not figures:
        parser.error(f"No CA-SDPS result tables to plot in {args.data}")
    fig_dir = args.data / "figure"
    fig_dir.mkdir(parents=True, exist_ok=True)
    for name, fig in figures:
        save_figure(fig, name, fig_dir, prop, font)
        print(f"Saved {fig_dir / name}.png")


if __name__ == "__main__":
    main()
