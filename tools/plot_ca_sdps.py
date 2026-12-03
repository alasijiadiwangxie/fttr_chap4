"""根据 CA-SDPS 仿真 CSV 数据绘制 PNG 图，采用项目出版样式。"""

from __future__ import annotations

import argparse
import csv
import re
from collections import defaultdict
from pathlib import Path
from statistics import mean

import matplotlib

matplotlib.use("Agg")
from matplotlib import font_manager, ft2font, pyplot as plt
from matplotlib.text import Text

from ca_sdps_design import FROZEN_FIXED_MBPS, FROZEN_HYST_LOWER_MBPS, FROZEN_HYST_UPPER_MBPS
from pon_experiment_io import ROOT

DATA_DIR = ROOT / "results/ca-sdps"
STYLE_PATH = ROOT / "assets/publication.mplstyle"

# 配色与中文图例映射
_STYLE_COLORS = matplotlib.rc_params_from_file(
    STYLE_PATH, use_default_template=False
)["axes.prop_cycle"].by_key()["color"]
POLICY_COLORS = {
    "always-lcm": _STYLE_COLORS[3],
    "always-hcm": _STYLE_COLORS[4],
    "fixed-threshold": _STYLE_COLORS[1],
    "hysteresis": _STYLE_COLORS[2],
    "ca-sdps": _STYLE_COLORS[0],
    "ca-no-channel": "#cc79a7",
    "ca-no-capacity": "#d55e00",
    "ca-no-residency": "#009e73",
}

POLICY_ZH = {
    "always-lcm": "Always LCM",
    "always-hcm": "Always HCM",
    "fixed-threshold": f"固定阈值 ({FROZEN_FIXED_MBPS} Mb/s)",
    "hysteresis": f"双阈值 ({FROZEN_HYST_LOWER_MBPS}/{FROZEN_HYST_UPPER_MBPS} Mb/s)",
    "ca-sdps": "CA-SDPS",
    "ca-no-channel": "去掉信道感知 (-Channel)",
    "ca-no-capacity": "去掉容量兜底 (-Capacity)",
    "ca-no-residency": "去掉回本驻留 (-Residency)",
}

RF_COLORS = {
    "clear": "#2b2d42",
    "primary": "#D46310",
    "wide": "#8d99ae",
    "secondary": "#0A6976",
    "secondary-per": "#75349B",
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
        Path("C:/Windows/Fonts/STZHONGS.TTF"),
        Path("C:/Windows/Fonts/simsun.ttc"),
        Path("C:/Windows/Fonts/msyh.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    )
    for p in candidates:
        if p is not None and p.is_file():
            return p
    raise FileNotFoundError("未找到中文字体文件（如 C:/Windows/Fonts/msyh.ttc）")


def setup_font(path: Path):
    plt.style.use(STYLE_PATH)
    font_manager.fontManager.addfont(str(path))
    chinese_family = font_manager.FontProperties(fname=str(path)).get_name()
    prop = font_manager.FontProperties(family=["Times New Roman", chinese_family], weight="bold")
    plt.rcParams.update({
        "font.family": ["Times New Roman", chinese_family],
        "font.weight": "bold",
        "axes.unicode_minus": False,
        "mathtext.fontset": "custom",
        "mathtext.rm": "Times New Roman:bold",
        "mathtext.it": "Times New Roman:bold:italic",
        "mathtext.bf": "Times New Roman:bold",
    })
    return prop, ft2font.FT2Font(str(path))


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def save_figure(fig, name: str, out_dir: Path, prop, font, *, dpi: float | None = 300):
    for node in fig.findobj(Text):
        txt = node.get_text()
        if not txt:
            continue
        if "$" not in txt:
            txt = re.sub(r"\s*（", " (", txt).replace("）", ")")
            node.set_text(txt)
            for ch in txt:
                if ord(ch) > 127 and not font.get_char_index(ord(ch)):
                    raise ValueError(f"字体缺少字符 {ch!r}（文本：{txt!r}）")
            sz = node.get_fontsize()
            node.set_fontproperties(prop)
            node.set_fontsize(sz)
        else:
            sz = node.get_fontsize()
            node.set_fontweight("bold")
            node.set_fontsize(sz)
    fig.savefig(out_dir / f"{name}.png", dpi=dpi, metadata={"Software": "FTTR CA-SDPS"})
    plt.close(fig)


def standalone_panels(count: int, size: tuple[float, float]):
    """为每项结论创建独立画布，避免结果文件包含拼版子图。"""
    return [plt.subplots(figsize=size, layout="constrained") for _ in range(count)]


def draw_fig1_crossover(s1_seeds: list[dict[str, str]], crossings: list[dict[str, str]]):
    """实验一：分别绘制功率差、时延和交点漂移。"""
    panels = standalone_panels(3, (6.5, 4.7))
    axes = [ax for _, ax in panels]
    ax_diff, ax_delay, ax_bar = axes

    rf_order = ("clear", "primary", "wide", "secondary", "secondary-per")
    cross_map = {r["rf"]: r for r in crossings}

    # 子图 A：由全网格 OLS 模型计算同一吞吐率下的功率差，零线交点为 G*。
    ax_diff.axhline(0.0, color="#333333", linestyle="--", linewidth=1.1)
    for i, rf in enumerate(rf_order):
        c_row = cross_map.get(rf)
        if c_row and c_row["crossover_mbps"] != "":
            lo = float(c_row["common_min_mbps"])
            hi = float(c_row["common_max_mbps"])
            xs = [lo + (hi - lo) * j / 100 for j in range(101)]
            ys = [(float(c_row["hcm_intercept_w"]) - float(c_row["lcm_intercept_w"]))
                  + (float(c_row["hcm_slope_w_per_mbps"]) - float(c_row["lcm_slope_w_per_mbps"])) * x
                  for x in xs]
            ax_diff.plot(xs, ys, color=RF_COLORS[rf], linestyle=("-", "--", "-.", ":", "-")[i],
                         linewidth=1.8, label=RF_SHORT_ZH[rf])
            cx = float(c_row["crossover_mbps"])
            ax_diff.scatter([cx], [0.0], marker=("o", "s", "^", "D", "P")[i],
                            color=RF_COLORS[rf], s=48, zorder=6, edgecolor="white", linewidth=0.8)

    ax_diff.axvline(26.0, color="#303030", linestyle=":", linewidth=1.1, label="固定门限 (26 Mb/s)")
    ax_diff.set_title("(a) 全网格线性拟合的等吞吐功率差", fontweight="bold")
    ax_diff.set_xlabel("有效成功吞吐量 Goodput（Mb/s）")
    ax_diff.set_ylabel("平均功率差 P_HCM - P_LCM（W）")
    ax_diff.legend(loc="upper right", fontsize=8.5, frameon=True)

    # 子图 B：只取 1500 B 子网格，避免把不同包长的时延误连成一条曲线。
    for rf in ("clear", "primary", "secondary-per"):
        sub = [r for r in s1_seeds if r["rf"] == rf and int(r["packet_bytes"]) == 1500]
        intervals = sorted({int(r["interval_us"]) for r in sub})
        for pol, ls, tag in (("always-lcm", "-", "LCM"), ("always-hcm", "--", "HCM")):
            pts = []
            for interval in intervals:
                cells = [r for r in sub if r["policy"] == pol and int(r["interval_us"]) == interval]
                if cells:
                    pts.append((mean(float(x["goodput_mbps"]) for x in cells),
                                mean(float(x["mean_delay_ms"]) for x in cells)))
            if pts:
                xs, ys = zip(*sorted(pts))
                ax_delay.plot(xs, ys, linestyle=ls, linewidth=1.7, color=RF_COLORS[rf],
                              label=f"{RF_SHORT_ZH[rf]}-{tag}")
    ax_delay.set_yscale("log")
    ax_delay.set_title("(b) 1500 B 子网格：平均时延–吞吐曲线", fontweight="bold")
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
    for y, v, hi in zip(ypos, vals, err_hi):
        ax_bar.text(v + hi + 0.8, y, f"{v:.2f} Mb/s", va="center", fontsize=9, fontweight="bold")
    ax_bar.axvline(vals[0], color="#2b2d42", linestyle="--", linewidth=1.0, alpha=0.6)
    ax_bar.set_yticks(ypos, labels)
    ax_bar.invert_yaxis()
    ax_bar.set_xlim(0, max(vals) * 1.25)
    ax_bar.set_title("(c) 仿真静态能耗交叉点 G* 双向漂移", fontweight="bold")
    ax_bar.set_xlabel("能耗交叉点吞吐率 G*（Mb/s）")

    return panels


def draw_fig2_interference(summary: list[dict[str, str]]):
    """实验二：六项指标各输出一张图。"""
    panels = standalone_panels(6, (6.5, 4.7))
    flat_axes = [ax for _, ax in panels]
    axes = [flat_axes[:3], flat_axes[3:]]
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

    for ax in flat_axes:
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.23), ncols=3, fontsize=7.5)
    return panels


def draw_fig3_ablation(summary: list[dict[str, str]]):
    """实验三：能耗、吞吐和时延分别出图。"""
    panels = standalone_panels(3, (6.8, 4.8))
    axes = [ax for _, ax in panels]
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

    for ax in axes:
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.25), ncols=3, fontsize=7.4)
    return panels


def draw_fig4_joint(summary: list[dict[str, str]]):
    """实验四：全网能耗、吞吐和时延分别出图。"""
    panels = standalone_panels(3, (7.0, 4.9))
    axes = [ax for _, ax in panels]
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

    for ax in axes:
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.23), ncols=3, fontsize=7.5)
    return panels


def draw_fig5_paper_crossover(
    p_seeds: list[dict[str, str]],
    p_fits: list[dict[str, str]],
    p_sizes: list[dict[str, str]],
):
    """论文交点复现：主结果和敏感性对比分别出图。"""
    panels = standalone_panels(2, (7.2, 5.1))
    ax_main, ax_cmp = [ax for _, ax in panels]
    fit_index = {(r["config_variant"], r["fit_scope"]): r for r in p_fits}
    variant = "ba24-mpdu8-poisson"

    # ---- (a) 主复现场景：100-1500 B 泊松到达（BA 24M, A-MPDU<=8）----
    sub = [r for r in p_seeds if r["config_variant"] == variant]
    lcm_pts = [(float(r["goodput_mbps"]), float(r["power_w_per_ap"])) for r in sub
               if r["policy"] == "always-lcm" and float(r["goodput_mbps"]) <= 82.0]
    hcm_pts = [(float(r["goodput_mbps"]), float(r["power_w_per_ap"])) for r in sub
               if r["policy"] == "always-hcm" and float(r["goodput_mbps"]) <= 82.0]

    for pts, col, lbl, mk in ((lcm_pts, "#0072b2", "总是-LCM（低功率档）", "o"),
                              (hcm_pts, "#d55e00", "总是-HCM（高功率档）", "s")):
        if pts:
            px, py = zip(*pts)
            ax_main.scatter(px, py, marker=mk, s=20, linewidths=0.6, edgecolor="white",
                            color=col, alpha=0.60, label=lbl)

    frow = fit_index.get((variant, "all_points"))
    frow_80 = fit_index.get((variant, "goodput_le_80"))
    if frow:
        la, lb = float(frow["lcm_intercept_w"]), float(frow["lcm_slope_w_per_mbps"])
        ha, hb = float(frow["hcm_intercept_w"]), float(frow["hcm_slope_w_per_mbps"])
        l_xmax = min(80.5, float(frow["lcm_max_goodput_mbps"]))
        lx_end = min(82.0, l_xmax)
        hx_end = 82.0
        # 95% Bootstrap CI 带
        if frow["bootstrap_ci95_low"] != "" and frow["bootstrap_ci95_high"] != "":
            lo, hi = float(frow["bootstrap_ci95_low"]), float(frow["bootstrap_ci95_high"])
            ax_main.axvspan(lo, hi, color="#d55e00", alpha=0.12, zorder=0,
                            label=f"95% Bootstrap CI [{lo:.2f}, {hi:.2f}]")
        ax_main.plot([0.0, lx_end], [la, la + lb * lx_end], color="#0072b2", linewidth=2.2,
                     label=f"LCM 回归 (R²={float(frow['lcm_r2']):.3f})")
        ax_main.plot([0.0, hx_end], [ha, ha + hb * hx_end], color="#d55e00", linewidth=2.2,
                     label=f"HCM 回归 (R²={float(frow['hcm_r2']):.3f})")
        if frow["crossover_mbps"] != "":
            cx = float(frow["crossover_mbps"])
            cy = la + lb * cx
            ax_main.axvline(cx, color="#111111", linestyle="--", linewidth=1.6, zorder=3)
            ax_main.scatter([cx], [cy], s=70, marker="*", color="#111111", zorder=5)
            divert = "命中论文跨区" if frow_80 and frow_80["crossover_mbps"] != "" else ""
            ax_main.text(cx + 1.0, cy + 0.18, f"G* = {cx:.2f} Mb/s{divert}", fontsize=10.5,
                         fontweight="bold", va="bottom", ha="left")

    # 参考线：论文 31 Mb/s 与本次 1500 B 泊松参考
    e5_row = fit_index.get(("e5-poisson-1500b", "e5_interp_mean"))
    ax_main.axvline(31.0, color="#7f8c8d", linestyle=":", linewidth=1.5, alpha=0.85,
                    label="论文参考值 (31 Mb/s)")
    if e5_row and e5_row["crossover_mbps"] != "":
        ref = float(e5_row["crossover_mbps"])
        ax_main.axvline(ref, color="#5c6b73", linestyle="-.", linewidth=1.3, alpha=0.8,
                        label=f"本次 1500B 泊松参考 ({ref:.2f} Mb/s)")

    ax_main.set_xlim(0, 82)
    ax_main.set_ylim(bottom=6.0)
    ax_main.set_xlabel("应用层有效吞吐量 Goodput（Mb/s）")
    ax_main.set_ylabel("AP 平均功率（W）")
    ax_main.set_title("(a) 本章复现：100-1500B 多包长 + 泊松到达（BA 24M, A-MPDU<=8）",
                      fontweight="bold")
    ax_main.legend(loc="lower right", fontsize=8.6, frameon=True)

    # ---- (b) 各场景交叉点对比（95% CI 误差棒）----
    bars: list[tuple[str, float, float, float, str]] = []
    if e5_row and e5_row["crossover_mbps"] != "":
        v = float(e5_row["crossover_mbps"])
        bars.append(("本次参考\n1500B 泊松", v, 0.0, 0.0, "#7f8c8d"))
    for vkey, lbl, col in (
        ("ba24-mpdu8-poisson", "多包长 + 泊松（本章主结果）", "#d55e00"),
        ("ba24-mpdu8", "多包长 + 固定间隔", "#0072b2"),
        ("ba24-agg64", "多包长周期 + 宽聚合 (<=64)", "#009e73"),
        ("ba6-mpdu8", "多包长周期 + 慢确认 (BA 6M)", "#cc79a7"),
        ("ba6-agg64", "慢确认 + 宽聚合", "#5c6b73"),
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
    ax_cmp.barh(ypos, vals, xerr=[err_lo, err_hi], height=0.55, color=b_cols, alpha=0.88,
                edgecolor="white", linewidth=0.6, capsize=4.0)
    for y, v, hi in zip(ypos, vals, err_hi):
        ax_cmp.text(v + hi + 0.6, y, f"{v:.2f} Mb/s", va="center", fontsize=9.0, fontweight="bold")
    ax_cmp.axvline(31.0, color="#7f8c8d", linestyle=":", linewidth=1.5, alpha=0.85,
                   label="论文参考值 (31 Mb/s)")
    ax_cmp.axvline(21.0, color="#2b2d42", linestyle="-.", linewidth=1.2, alpha=0.7,
                   label="本次 1500B 泊松参考 (~21 Mb/s)")
    ax_cmp.set_yticks(ypos, [b[0] for b in bars], fontsize=8.8)
    ax_cmp.invert_yaxis()
    max_right = max(v + hi for v, hi in zip(vals, err_hi))
    ax_cmp.set_xlim(0, max(max_right, 40.0) * 1.20)
    ax_cmp.set_xlabel("功率交叉点 G*（Mb/s）")
    ax_cmp.set_title("(b) 各场景交叉点对比（误差棒 = 95% Bootstrap CI）", fontweight="bold")
    ax_cmp.legend(loc="lower right", fontsize=8.5, frameon=True)

    return panels


def draw_fig6_joint_ac_tcont(ac_summary: list[dict[str, str]]):
    """光无线四类业务：两类场景、上行拆解和分向时延分别出图。"""
    panels = standalone_panels(4, (7.0, 5.0))
    ax_mix, ax_cca, ax_ul, ax_dir = [ax for _, ax in panels]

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
    plot_both_bars(ax_cca, "joint-4sfu-55-cca", "(b) 4-SFU 五阶段强 CCA 干扰（55M/AP）：四类业务双向端到端时延", True)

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

    return panels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA_DIR)
    parser.add_argument("--font", type=Path)
    args = parser.parse_args()

    prop, font = setup_font(resolve_font(args.font))
    data = args.data / "csv"
    figures = []
    def add_panels(names, panels):
        assert len(names) == len(panels)
        for name, (fig, ax) in zip(names, panels):
            ax.set_title(re.sub(r"^\([a-f]\)\s*", "", ax.get_title()), fontweight="bold")
            figures.append((name, fig))

    crossing_table = data / "suite1-crossings.csv"
    if crossing_table.is_file():
        seeds = read_csv(data / "suite1-crossover-seeds.csv")
        add_panels(("01-power-difference", "01-delay-1500b", "01-crossover-shift"),
                   draw_fig1_crossover(seeds, read_csv(crossing_table)))
    summary_table = data / "ca-sdps-summary.csv"
    if summary_table.is_file():
        summary = read_csv(summary_table)
        suites = {row["suite"] for row in summary}
        for suite, names, draw in (
            ("02-interference", ("02-duty-energy", "02-duty-goodput", "02-duty-delay",
                                 "02-case-energy", "02-case-goodput", "02-case-delay"), draw_fig2_interference),
            ("03-ablation", ("03-ablation-energy", "03-ablation-goodput", "03-ablation-delay"), draw_fig3_ablation),
            ("04-joint", ("04-joint-energy", "04-joint-goodput", "04-joint-delay"), draw_fig4_joint),
        ):
            if suite in suites:
                add_panels(names, draw(summary))
    paper_fit_table = data / "paper-crossover-fits.csv"
    if paper_fit_table.is_file():
        p_seeds = read_csv(data / "paper-crossover-seeds.csv")
        p_fits = read_csv(paper_fit_table)
        p_sizes = read_csv(data / "paper-crossover-by-size.csv")
        add_panels(("05-paper-power-fit", "05-paper-variant-crossings"),
                   draw_fig5_paper_crossover(p_seeds, p_fits, p_sizes))
    joint_ac_table = data / "joint-ac-tcont-summary.csv"
    if joint_ac_table.is_file():
        add_panels(("06-mixed-ac-delay", "06-cca-ac-delay", "06-uplink-delay-parts", "06-dl-ul-delay"),
                   draw_fig6_joint_ac_tcont(read_csv(joint_ac_table)))
    if not figures:
        parser.error(f"No CA-SDPS result tables to plot in {args.data}")
    fig_dir = args.data / "figure"
    fig_dir.mkdir(parents=True, exist_ok=True)
    for name, fig in figures:
        save_figure(fig, name, fig_dir, prop, font)
        print(f"Saved {fig_dir / name}.png")


if __name__ == "__main__":
    main()
