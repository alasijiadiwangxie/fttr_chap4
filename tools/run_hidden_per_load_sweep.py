"""Sweep strong hidden secondary-channel PER load with five online policies."""

from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from hashlib import sha256
from math import ceil, isfinite, log10
from pathlib import Path
from time import monotonic

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.legend_handler import HandlerLine2D
from matplotlib.lines import Line2D
from matplotlib.ticker import AutoMinorLocator, FuncFormatter, LogLocator, MultipleLocator, NullFormatter, ScalarFormatter

from ca_sdps_design import CA_SDPS, FIXED, FORMAL_SEEDS, HCM, HYST, LCM, MAIN_POLICIES, build_scenarios
from ca_sdps_run import (PAIRED_COLUMNS, SEED_COLUMNS, SUMMARY_COLUMNS,
                         compile_trace_runner, evaluate_batch, summarize_and_pair)
from plot_ca_sdps import POLICY_COLORS, POLICY_ZH, read_csv, resolve_font, save_figure, setup_font
from pon_experiment_io import ROOT, create_experiment_directory, write_csv


ORIGINAL_LOADS_MBPS = (10, 15, 20, 24, 28, 32, 34, 36, 38, 40, 42, 45, 48, 50, 55, 60)
LOADS_MBPS = tuple(sorted((*ORIGINAL_LOADS_MBPS, 30)))
PLOT_LOAD_STEP_MBPS = 10
METRICS = (
    ("mean_delay_ms_mean", "时延", "平均端到端时延 (ms)", None),
    ("goodput_mbps_mean", "吞吐", "有效吞吐量 (Mb/s)", 10),
    ("complete_energy_j_mean", "能耗", "完整结算 AP 能耗 (J)", 1),
)
# 对齐 fttr_plot 视觉规范：
# - 形状优先级：正方形 s、上三角 ^ 优先，不够补菱形 D、圆形 o（不用倒三角 v）；
# - 实线系列：实线 + 实心填色（纯黑描边），作为重合段底层；
# - 虚线系列：虚线 + 中间镂空（mfc="none"），虚线贯穿，作为重合段顶层；
# - 主图与图例按点型视觉高度归一化（菱形 D 自动缩至 0.74x、上三角 ^ 0.94x），避免忽大忽小。
_MARKER_VISUAL_FACTOR = {"s": 1.00, "o": 1.03, "^": 0.94, "D": 0.74}


def _norm_ms(marker: str, target_pt: float, *, hollow: bool = False) -> float:
    return round(target_pt * _MARKER_VISUAL_FACTOR.get(marker, 1.0) * (0.95 if hollow else 1.0), 2)


CURVE_STYLES = {
    LCM: dict(marker="o", linestyle="-", linewidth=1.85, markersize=_norm_ms("o", 5.8, hollow=False),
              markerfacecolor="#FFC000", markeredgecolor="black", markeredgewidth=1.15, zorder=2.4),
    HCM: dict(marker="s", linestyle="-", linewidth=1.8, markersize=_norm_ms("s", 5.8, hollow=False),
              markerfacecolor="#0070C0", markeredgecolor="black", markeredgewidth=1.15, zorder=2.2),
    FIXED: dict(marker="D", linestyle=(0, (4.2, 2.8)), linewidth=1.8, markersize=_norm_ms("D", 7.4, hollow=True),
                dash_capstyle="round", markerfacecolor="none", markeredgewidth=1.55, zorder=2.8),
    HYST: dict(marker="^", linestyle=(3.5, (4.2, 2.8)), linewidth=1.8, markersize=_norm_ms("^", 7.4, hollow=True),
               dash_capstyle="round", markerfacecolor="none", markeredgewidth=1.55, zorder=3.0),
    CA_SDPS: dict(marker="s", linestyle=(0, (4.2, 2.8)), linewidth=1.8, markersize=_norm_ms("s", 7.6, hollow=True),
                  dash_capstyle="round", markerfacecolor="none", markeredgewidth=1.6, zorder=3.4),
}


class _SymmetricDashLineHandler(HandlerLine2D):
    """统一图例形状视觉大小与线/形比例（约 3.4:1），实线全实心，虚线呈对称 `- □ -` / `- △ -`。"""

    def create_artists(
        self, legend, orig_handle, xdescent, ydescent, width, height, fontsize, trans
    ):
        if not isinstance(orig_handle, Line2D):
            return super().create_artists(
                legend, orig_handle, xdescent, ydescent, width, height, fontsize, trans
            )
        xdata, _ = self.get_xdata(legend, xdescent, ydescent, width, height, fontsize)
        x0, x1 = float(xdata[0]), float(xdata[-1])
        span = x1 - x0
        xm = 0.5 * (x0 + x1)
        ym = (height - ydescent) / 2.0

        color = orig_handle.get_color()
        lw = orig_handle.get_linewidth()
        if not orig_handle.is_dashed():
            fracs = ((0.00, 1.00),)
        else:
            fracs = ((0.00, 0.19), (0.40, 0.60), (0.81, 1.00))

        artists = []
        for a, b in fracs:
            seg = Line2D(
                [x0 + a * span, x0 + b * span],
                [ym, ym],
                color=color,
                linewidth=lw,
                linestyle="-",
                solid_capstyle="round",
            )
            seg.set_transform(trans)
            artists.append(seg)

        marker = orig_handle.get_marker()
        hollow = str(orig_handle.get_markerfacecolor()).lower() == "none"
        target_pt = max(6.5, fontsize * 0.74)
        mk = Line2D(
            [xm],
            [ym],
            linestyle="none",
            marker=marker,
            markersize=_norm_ms(marker, target_pt, hollow=hollow) * legend.markerscale,
            markerfacecolor=orig_handle.get_markerfacecolor(),
            markeredgecolor=orig_handle.get_markeredgecolor(),
            markeredgewidth=orig_handle.get_markeredgewidth(),
        )
        mk.set_transform(trans)
        artists.append(mk)
        return artists


def _format_log10_power(value: float, _pos: int) -> str:
    if value <= 0:
        return ""
    exp = round(log10(value))
    if abs(log10(value) - exp) > 1e-6:
        return ""
    return rf"$10^{{{exp}}}$"


def scenarios_for_loads():
    template = next(s for s in build_scenarios("02-interference")
                    if s.name == "hidden-sec-per-038-strong")
    return [replace(template, name=f"hidden-sec-per-{load:03d}-strong",
                    per_ap_mbps=load, traffic_key=f"ca-mixed-{load}")
            for load in LOADS_MBPS]


def draw_figures(summary: list[dict], figure_dir: Path) -> None:
    by_key = {(int(r["configured_load_per_ap_mbps"]), r["policy"]): r for r in summary}
    loads = tuple(sorted({load for load, _ in by_key}))
    expected = {(load, policy) for load in loads for policy in MAIN_POLICIES}
    if (loads not in (ORIGINAL_LOADS_MBPS, LOADS_MBPS)
            or by_key.keys() != expected or len(by_key) != len(summary)):
        raise ValueError("Expected one summary row for each load and policy")
    plot_loads = [load for load in loads if load % PLOT_LOAD_STEP_MBPS == 0]

    prop, font = setup_font(resolve_font(None))
    figure_dir.mkdir(parents=True, exist_ok=True)
    for value_key, title, ylabel, y_step in METRICS:
        series = {
            policy: [float(by_key[load, policy][value_key]) for load in plot_loads]
            for policy in MAIN_POLICIES
        }
        if not all(isfinite(value) for values in series.values() for value in values):
            raise ValueError(f"Nonfinite values in {value_key}")
        if y_step is None and any(value <= 0 for values in series.values() for value in values):
            raise ValueError(f"Log scale requires positive means in {value_key}")
        fig, ax = plt.subplots(layout="constrained")
        handles = []
        labels = []
        for policy in MAIN_POLICIES:
            (line,) = ax.plot(plot_loads, series[policy], color=POLICY_COLORS[policy],
                              label=POLICY_ZH[policy], **CURVE_STYLES[policy])
            handles.append(line)
            labels.append(POLICY_ZH[policy])

        ax.grid(False)
        ax.grid(True, which="major", axis="both", color="#D8D8D8", linestyle=":", linewidth=0.7)
        ax.grid(True, which="minor", axis="y", color="#ECECEC", linestyle=":", linewidth=0.45)
        ax.xaxis.set_major_locator(MultipleLocator(PLOT_LOAD_STEP_MBPS))
        ax.tick_params(axis="x", which="minor", bottom=False, top=False, length=0)
        ax.tick_params(axis="y", which="minor", direction="out", length=2.2, width=0.7, left=True, right=False)

        if y_step is None:
            ax.set_yscale("log", base=10)
            ax.yaxis.set_major_locator(LogLocator(base=10, subs=(1.0,), numticks=12))
            ax.yaxis.set_minor_locator(LogLocator(base=10, subs=tuple(range(2, 10)), numticks=100))
            ax.yaxis.set_major_formatter(FuncFormatter(_format_log10_power))
            ax.yaxis.set_minor_formatter(NullFormatter())
            ax.set_ylim(0.2, 300.0)
        else:
            ax.yaxis.set_major_locator(MultipleLocator(y_step))
            ax.yaxis.set_minor_locator(AutoMinorLocator(5))
            fmt = ScalarFormatter(useOffset=False)
            fmt.set_scientific(False)
            ax.yaxis.set_major_formatter(fmt)

        if title == "吞吐":
            ax.set_ylim(0, 50)
        elif title == "能耗":
            ax.set_ylim(3, 10)

        ax.set_xlim(min(plot_loads) - 3.5, max(plot_loads) + 3.5)
        ax.set_xlabel("每 AP 注入负载 (Mb/s)")
        ax.set_ylabel(ylabel)

        # 图例策略：能耗与时延左上角有自然大片空白，采用图内细黑方框；吞吐采用紧贴顶边的无框 3 列 2 行居中图例，且加大两行间距。
        handler_map = {Line2D: _SymmetricDashLineHandler()}
        if title == "吞吐":
            ax.legend(
                handles,
                labels,
                loc="lower center",
                bbox_to_anchor=(0.46, 1.02),
                ncols=3,
                frameon=False,
                fontsize=9.0,
                handlelength=2.6,
                handletextpad=0.42,
                columnspacing=0.9,
                labelspacing=0.62,
                borderaxespad=0.0,
                numpoints=1,
                handler_map=handler_map,
            )
        else:
            leg = ax.legend(
                loc="upper left",
                ncols=1,
                fontsize=9.5,
                frameon=True,
                facecolor="white",
                edgecolor="black",
                framealpha=1.0,
                fancybox=False,
                handlelength=2.65,
                handletextpad=0.45,
                labelspacing=0.44,
                borderpad=0.45,
                numpoints=1,
                handler_map=handler_map,
            )
            leg.get_frame().set_linewidth(0.9)

        save_figure(fig, f"hidden-per-{title}", figure_dir, prop, font, dpi=300)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jar", type=Path)
    parser.add_argument("--work", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--plot-only", type=Path, metavar="RESULT_DIR",
                        help="Redraw figures from an existing result directory")
    parser.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 4))
    parser.add_argument("--seeds", type=int, default=len(FORMAL_SEEDS))
    args = parser.parse_args()
    if args.plot_only is not None:
        if any(arg is not None for arg in (args.jar, args.work, args.output)):
            parser.error("--plot-only cannot be combined with --jar, --work, or --output")
        summary = read_csv(args.plot_only / "csv/ca-sdps-summary.csv")
        draw_figures(summary, args.plot_only / "figure")
        return
    if any(arg is None for arg in (args.jar, args.work, args.output)):
        parser.error("simulation requires --jar, --work, and --output")
    if not 1 <= args.seeds <= len(FORMAL_SEEDS):
        parser.error("--seeds must be between 1 and the formal seed count")
    if args.workers < 1:
        parser.error("--workers must be positive")
    output = create_experiment_directory(ROOT / "results", args.output)
    csv_dir = output / "csv"
    csv_dir.mkdir()
    args.work.mkdir(parents=True, exist_ok=True)

    scenarios = scenarios_for_loads()
    seeds = FORMAL_SEEDS[:args.seeds]
    groups = [[(scenario, seed, policy) for policy in MAIN_POLICIES]
              for scenario in scenarios for seed in seeds]
    batches = [[*groups[i], *groups[i + 1]] if i + 1 < len(groups) else groups[i]
               for i in range(0, len(groups), 2)]
    command = compile_trace_runner(args.jar, args.work)
    t0 = monotonic()
    rows: list[dict] = []
    print(f"Running {len(groups) * len(MAIN_POLICIES)} simulations in {len(batches)} batches...", flush=True)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for batch_rows in pool.map(evaluate_batch,
                                   ((batch, command, args.work) for batch in batches)):
            rows.extend(batch_rows)
            if len(rows) % 100 == 0 or len(rows) == len(groups) * len(MAIN_POLICIES):
                print(f"  {len(rows)}/{len(groups) * len(MAIN_POLICIES)}", flush=True)

    summary, paired = summarize_and_pair(rows)
    write_csv(csv_dir / "ca-sdps-seeds.csv", SEED_COLUMNS, rows)
    write_csv(csv_dir / "ca-sdps-summary.csv", SUMMARY_COLUMNS, summary)
    write_csv(csv_dir / "ca-sdps-paired.csv", PAIRED_COLUMNS, paired)
    draw_figures(summary, output / "figure")
    manifest = {
        "experiment": "hidden-secondary-per-load-sweep",
        "loads_mbps": list(LOADS_MBPS),
        "policies": list(MAIN_POLICIES),
        "seeds": list(seeds),
        "source_scenario": "hidden-sec-per-038-strong in ca_sdps_design.py",
        "energy_endpoint": "same generated input and common MAC settlement end per scenario/seed",
        "jar_sha256": sha256(args.jar.read_bytes()).hexdigest(),
        "source_sha256": {
            name: sha256((ROOT / name).read_bytes()).hexdigest()
            for name in ("tools/run_hidden_per_load_sweep.py", "tools/ca_sdps_run.py",
                         "tools/ca_sdps_design.py", "tools/plot_ca_sdps.py",
                         "assets/publication.mplstyle")
        },
        "runs": len(rows),
        "elapsed_seconds": round(monotonic() - t0, 2),
    }
    (csv_dir / "experiment-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Done: {output}", flush=True)


if __name__ == "__main__":
    main()
