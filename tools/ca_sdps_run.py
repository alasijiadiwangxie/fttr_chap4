"""并行执行 CA-SDPS 四组实验，逐包/逐瓦对账并输出三大核心评价指标统计表。"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import subprocess
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from random import Random
from statistics import mean, stdev
from time import monotonic

from ca_sdps_design import (
    CA_NO_CAPACITY,
    CA_NO_CHANNEL,
    CA_NO_RESIDENCY,
    CA_SDPS,
    FIXED,
    FORMAL_SEEDS,
    HCM,
    HYST,
    LCM,
    POWERS,
    Scenario,
    build_scenarios,
    build_properties,
    interference_pulses,
    packet_fixture,
)
from pon_experiment_io import ROOT, require, write_csv
from run_b4_ap_switch import STATES, by_summary, trace_durations, watts_times_ns
from verify_c1_ap_observation import time_ns, write_properties
from verify_c2b1_sinr_per import parse_trace
from verify_c_phase import endpoint_state, events, packet_inputs
from verify_d1_mode_control import INITIAL, JAR, audit_switches

WORK_DIR = ROOT / "target/ca-sdps"
E5_CROSSOVER_SEEDS = ROOT / "tools/fixtures/e5-static-seeds.csv"

# 双侧 95% Student-t 临界值表（df = n - 1）
T_CRIT_95 = {
    1: 12.7062, 2: 4.3027, 3: 3.1824, 4: 2.7764, 5: 2.5706,
    6: 2.4469, 7: 2.3646, 8: 2.3060, 9: 2.2622, 10: 2.2281,
}

SEED_COLUMNS = (
    "suite", "scenario", "seed", "policy", "power_profile", "rf", "duty_percent", "rf_intensity",
    "sfus", "stas_per_sfu", "uplink_share", "configured_load_per_ap_mbps", "window_us",
    # 三大核心指标
    "complete_energy_j", "power_w_per_ap", "goodput_mbps", "goodput_mbps_per_ap", "mean_delay_ms",
    # 能耗拆解与辅助归因诊断字段
    "window_energy_j", "drain_energy_j", "radio_uj", "scan_uj", "drain_uj", "switch_energy_uj",
    "generated", "delivered_window", "delivered_final", "dropped_final", "unsettled_final", "backlog_window",
    "final_success_pct", "vo_mean_delay_ms", "p95_delay_ms",
    "switches_completed", "hcm_pct", "dl_mean_mpdus_per_ppdu",
    "capacity_requests", "economical_requests", "sinr_errors", "retries", "pon_actual_bytes",
    "input_sha256", "rf_sha256",
)

SUMMARY_COLUMNS = (
    "suite", "scenario", "policy", "power_profile", "rf", "duty_percent", "rf_intensity",
    "sfus", "configured_load_per_ap_mbps", "n_seeds",
    "complete_energy_j_mean", "complete_energy_j_ci95",
    "power_w_per_ap_mean", "power_w_per_ap_ci95",
    "goodput_mbps_mean", "goodput_mbps_ci95",
    "mean_delay_ms_mean", "mean_delay_ms_ci95",
    "vo_mean_delay_ms_mean", "p95_delay_ms_mean",
    "scan_energy_j_mean", "switches_mean", "hcm_pct_mean", "backlog_mean", "ampdu_depth_mean",
    "capacity_requests_mean", "economical_requests_mean", "final_success_pct_mean",
)

PAIRED_COLUMNS = (
    "suite", "scenario", "power_profile", "rf", "duty_percent", "rf_intensity",
    "sfus", "configured_load_per_ap_mbps", "subject_policy", "baseline_policy", "n_seeds",
    "subject_energy_j", "baseline_energy_j",
    "energy_saving_j_mean", "energy_saving_pct_mean", "energy_saving_pct_ci95",
    "subject_goodput_mbps", "baseline_goodput_mbps", "goodput_retention_pct_mean", "valid_saving_99pct",
    "subject_delay_ms", "baseline_delay_ms", "delay_delta_ms_mean", "delay_delta_ms_ci95",
)

CROSSING_COLUMNS = (
    "rf", "rf_label_zh", "common_min_mbps", "common_max_mbps", "lcm_max_goodput_mbps", "hcm_max_goodput_mbps",
    "crossover_mbps", "bootstrap_ci95_low", "bootstrap_ci95_high", "crossover_shift_mbps",
    "smallest_hcm_minus_lcm_w", "largest_hcm_minus_lcm_w",
)


def mean_ci95(values: list[float]) -> tuple[float, float]:
    if not values:
        return float("nan"), float("nan")
    m = mean(values)
    if len(values) < 2:
        return m, 0.0
    sd = stdev(values)
    t_val = T_CRIT_95.get(len(values) - 1, 1.96)
    return m, t_val * sd / math.sqrt(len(values))


def quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))
    return ordered[idx]


def compile_trace_runner(jar: Path, work: Path) -> list[str]:
    classes = work / "classes"
    classes.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["javac", "-encoding", "UTF-8", "-cp", str(jar), "-d", str(classes), str(ROOT / "tools/java/CaTrace.java")],
        check=True,
    )
    return ["java", "-Xmx1024m", "-cp", os.pathsep.join((str(jar), str(classes))), "CaTrace"]


def account_energy(name: str, rows: list[dict[str, str]], initial: dict[str, str], end_ns: int,
                   drained_ns: int, switches: dict[str, list[dict]], settings: dict[str, str], power_profile: str):
    activity = events(rows, "WIFI_AP_ACTIVITY_CHANGE")
    scans = [r for r in events(rows, "WIFI_CHANNEL_SCAN") if r.get("phase") == "END"]
    powers = {
        mode.upper(): [Decimal(w) for w in POWERS[power_profile][mode]]
        for mode in ("lcm", "hcm")
    }
    scan_w = Decimal(settings.get("wifi.channel.scan.power.w", "0"))
    per_sfu = {}
    for sfu, start_mode in initial.items():
        sfu_activity = [r for r in activity if r["sfu_id"] == sfu]
        sfu_switches = switches[sfu]

        def integrate(limit_ns: int):
            by_state = trace_durations(
                [r for r in sfu_activity if time_ns(r) <= limit_ns], int(sfu), start_mode, limit_ns, sfu_switches
            )
            durations = {f"{state}_ns": sum(vals[i] for vals in by_state.values()) for i, state in enumerate(STATES)}
            require(sum(durations.values()) == limit_ns, f"{name}: B2 duration sum mismatch")
            regular = sum(
                watts_times_ns(watts, by_state[ap_mode][i])
                for ap_mode, state_powers in powers.items()
                for i, watts in enumerate(state_powers)
            )
            sw_uj = sum(
                (watts_times_ns(s["power"], max(0, min(s["finish_ns"], limit_ns) - s["start_ns"])) for s in sfu_switches),
                Decimal(0),
            )
            return regular + sw_uj, sw_uj, durations, sum(by_state["HCM"])

        radio_win, sw_win, durations, hcm_ns = integrate(end_ns)
        energy_summary = by_summary(rows, "WIFI_AP_ENERGY", sfu_id=sfu)
        activity_summary = by_summary(rows, "WIFI_AP_ACTIVITY", sfu_id=sfu)
        require(
            Decimal(energy_summary["total_energy_uj"]) == radio_win
            and all(int(activity_summary[k]) == v for k, v in durations.items()),
            f"{name}: window energy/activity mismatch on SFU {sfu}",
        )
        sfu_scans = [r for r in scans if r["sfu_id"] == sfu]
        scan_slice = lambda r, lim: watts_times_ns(scan_w, max(0, min(lim, int(r["ended_ns"])) - int(r["started_ns"])))
        require(
            all(Decimal(r["extra_energy_uj"]) == scan_slice(r, end_ns) for r in sfu_scans),
            f"{name}: scan energy reconciliation failed on SFU {sfu}",
        )
        scan_win = sum((scan_slice(r, end_ns) for r in sfu_scans), Decimal(0))
        radio_full = integrate(drained_ns)[0] if drained_ns > end_ns else radio_win
        scan_full = sum((scan_slice(r, drained_ns) for r in sfu_scans), Decimal(0))
        drain_uj = (radio_full - radio_win) + (scan_full - scan_win)
        per_sfu[sfu] = {
            "radio_uj": radio_win,
            "scan_uj": scan_win,
            "window_uj": radio_win + scan_win,
            "drain_uj": drain_uj,
            "complete_uj": radio_win + scan_win + drain_uj,
            "switch_energy_uj": sw_win,
            "hcm_ns": hcm_ns,
            "switches_completed": sum(s["finish_ns"] <= end_ns for s in sfu_switches),
        }

    net_summary = by_summary(rows, "WIFI_AP_ENERGY_NETWORK")
    require(
        sum(v["radio_uj"] for v in per_sfu.values()) == Decimal(net_summary["total_energy_uj"]),
        f"{name}: network radio energy mismatch",
    )
    totals = {k: sum(v[k] for v in per_sfu.values()) for k in next(iter(per_sfu.values()))}
    return totals


def evaluate_batch(batch_spec: tuple[list[tuple[Scenario, int, str]], list[str], Path]) -> list[dict]:
    """单工作进程内打包写出配置、调用一次 CaTrace 执行批处理并完成全量对账。"""
    items, command, work_root = batch_spec
    pid_dir = work_root / f"worker-{os.getpid()}"
    pid_dir.mkdir(parents=True, exist_ok=True)

    prepared = []
    cmd_args: list[str] = []
    for scenario, seed, policy in items:
        run_id = f"{scenario.name}__{seed}__{policy}"
        packets = packet_fixture(scenario, seed)
        pulses = interference_pulses(scenario, seed)
        settings = build_properties(scenario, seed, policy, packets, pulses)
        keep_files = seed == FORMAL_SEEDS[0] and scenario.name in (
            "duty-secondary-024-35", "hidden-sec-per-038-strong", "dyn-step-sec-per", "joint-2sfu-55-cca"
        )
        target_dir = (work_root / "samples") if keep_files else pid_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        cfg_path = target_dir / f"{run_id}.properties"
        log_path = target_dir / f"{run_id}.log"
        write_properties(cfg_path, settings)
        cmd_args.extend((str(cfg_path), str(log_path)))
        prepared.append((scenario, seed, policy, run_id, settings, pulses, cfg_path, log_path, keep_files))

    proc = subprocess.run([*command, *cmd_args], capture_output=True, check=False, timeout=900)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"CaTrace batch failed: {err}")

    results: list[dict] = []
    for scenario, seed, policy, run_id, settings, pulses, cfg_path, log_path, keep_files in prepared:
        raw = log_path.read_text(encoding="utf-8")
        if not keep_files:
            log_path.unlink(missing_ok=True)
            cfg_path.unlink(missing_ok=True)

        rows = parse_trace(raw)
        packets = packet_inputs(rows, settings)
        input_sha = sha256(repr(list(packets.items())).encode("utf-8")).hexdigest()
        rf_sha = sha256(repr(pulses).encode("utf-8")).hexdigest()

        end_ns = scenario.window_us * 1_000
        terminal_ids = {
            r["packet_id"] for r in rows
            if r.get("event") in ("DELIVERED", "WIFI_RETRY_LIMIT_DROP", "WIFI_COLLISION_DROP")
        }
        unsettled = set(packets) - terminal_ids
        require(not unsettled, f"{run_id}: unexpected unsettled packets ({len(unsettled)}) under giant-complete-recovery")

        delivery, drops, _ = endpoint_state(run_id, rows, packets)
        require(len(packets) == len(delivery) + len(drops), f"{run_id}: packet conservation violated")

        initial = {r["sfu_id"]: r["current_mode"] for r in events(rows, INITIAL)}
        switches = audit_switches(run_id, rows, settings, end_ns)
        drained_ns = max(
            end_ns,
            *(delivery.values() or (end_ns,)),
            *(drops.values() or (end_ns,)),
            *(time_ns(r) for r in events(rows, "WIFI_AP_ACTIVITY_CHANGE")),
        )
        energy = account_energy(run_id, rows, initial, end_ns, drained_ns, switches, settings, scenario.power)

        # 统计三大核心指标
        window_bits = sum(packets[p][1] * 8 for p, t_del in delivery.items() if t_del <= end_ns)
        goodput_mbps = window_bits * 1_000.0 / end_ns
        all_delays_ms = [(delivery[p] - packets[p][0]) / 1e6 for p in delivery]
        vo_delays_ms = [(delivery[p] - packets[p][0]) / 1e6 for p in delivery if packets[p][2] == "VO"]
        mean_delay_ms = mean(all_delays_ms) if all_delays_ms else 0.0
        vo_mean_delay_ms = mean(vo_delays_ms) if vo_delays_ms else 0.0
        p95_delay_ms = quantile(all_delays_ms, 0.95)

        delivered_win = sum(t_del <= end_ns for t_del in delivery.values())
        dropped_win = sum(t_drop <= end_ns for t_drop in drops.values())
        backlog_win = len(packets) - delivered_win - dropped_win

        # 统计下行平均 A-MPDU 聚合深度
        dl_packets = {p for p, info in packets.items() if info[3] == "DL"}
        dl_ppdu_keys = set()
        dl_mpdu_attempts = 0
        for r in events(rows, "WIFI_MAC_ATTEMPT"):
            if r["packet_id"] in dl_packets and time_ns(r) <= end_ns:
                dl_mpdu_attempts += 1
                dl_ppdu_keys.add((r["sfu_id"], time_ns(r)))
        mean_ampdu = dl_mpdu_attempts / len(dl_ppdu_keys) if dl_ppdu_keys else 0.0

        # 审计 CA-SDPS 决策事件与正交消融行为不变量
        ca_rows = events(rows, "WIFI_AP_CA_DECISION")
        if policy.startswith("ca-") or policy == CA_SDPS:
            require(bool(ca_rows), f"{run_id}: missing WIFI_AP_CA_DECISION events")
            if policy == CA_NO_CHANNEL:
                require(
                    energy["scan_uj"] == 0 and all(r["reason"] != "CHANNEL_UNCERTAIN" for r in ca_rows),
                    f"{run_id}: ca-no-channel violated channel-blind invariant",
                )
            if policy == CA_NO_CAPACITY:
                require(
                    all(r["reason"] != "CAPACITY_RECOVERY" for r in ca_rows),
                    f"{run_id}: ca-no-capacity triggered CAPACITY_RECOVERY",
                )
            if policy == CA_NO_RESIDENCY:
                require(
                    all(float(r["return_reserve_uj"]) == 0.0 and float(r["margin_uj"]) == 0.0
                        and r["reason"] not in ("RESIDENCY_HOLD", "REVERSE_HYSTERESIS") for r in ca_rows),
                    f"{run_id}: ca-no-residency violated residency-off invariant",
                )
            require(
                all(a["finish_ns"] < b["start_ns"] for ss in switches.values() for a, b in zip(ss, ss[1:])),
                f"{run_id}: overlapping or immediate switch reversal",
            )

        audit_row = by_summary(rows, "CA_AUDIT")
        complete_j = float(energy["complete_uj"]) / 1e6
        win_j = float(energy["window_uj"]) / 1e6
        drain_j = float(energy["drain_uj"]) / 1e6
        power_w_per_ap = float(energy["window_uj"]) * 1_000.0 / (end_ns * scenario.sfus)

        results.append({
            "suite": scenario.suite,
            "scenario": scenario.name,
            "seed": seed,
            "policy": policy,
            "power_profile": scenario.power,
            "rf": scenario.rf,
            "duty_percent": scenario.duty,
            "rf_intensity": scenario.intensity if scenario.rf != "clear" else "",
            "sfus": scenario.sfus,
            "stas_per_sfu": scenario.stas_per_sfu,
            "uplink_share": scenario.uplink_share,
            "configured_load_per_ap_mbps": scenario.per_ap_mbps,
            "window_us": scenario.window_us,
            "complete_energy_j": round(complete_j, 8),
            "power_w_per_ap": round(power_w_per_ap, 8),
            "goodput_mbps": round(goodput_mbps, 6),
            "goodput_mbps_per_ap": round(goodput_mbps / scenario.sfus, 6),
            "mean_delay_ms": round(mean_delay_ms, 6),
            "window_energy_j": round(win_j, 8),
            "drain_energy_j": round(drain_j, 8),
            "radio_uj": float(energy["radio_uj"]),
            "scan_uj": float(energy["scan_uj"]),
            "drain_uj": float(energy["drain_uj"]),
            "switch_energy_uj": float(energy["switch_energy_uj"]),
            "generated": len(packets),
            "delivered_window": delivered_win,
            "delivered_final": len(delivery),
            "dropped_final": len(drops),
            "unsettled_final": len(unsettled),
            "backlog_window": backlog_win,
            "final_success_pct": round(100.0 * len(delivery) / max(1, len(packets)), 4),
            "vo_mean_delay_ms": round(vo_mean_delay_ms, 6),
            "p95_delay_ms": round(p95_delay_ms, 6),
            "switches_completed": int(energy["switches_completed"]),
            "hcm_pct": round(100.0 * float(energy["hcm_ns"]) / (end_ns * scenario.sfus), 4),
            "dl_mean_mpdus_per_ppdu": round(mean_ampdu, 4),
            "capacity_requests": sum(r["reason"] == "CAPACITY_RECOVERY" for r in ca_rows),
            "economical_requests": sum(r["reason"] == "ECONOMICAL_SWITCH" for r in ca_rows),
            "sinr_errors": int(audit_row["sinr_errors"]),
            "retries": int(audit_row["retries"]),
            "pon_actual_bytes": int(audit_row["actual_bytes"]),
            "input_sha256": input_sha,
            "rf_sha256": rf_sha,
        })
    return results


def _interp_curve(curve: list[tuple[float, float]], x: float) -> float:
    for (x0, y0), (x1, y1) in pairwise(curve):
        if x0 <= x <= x1 and x1 > x0:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    for cx, cy in curve:
        if cx == x:
            return cy
    raise ValueError(f"Point {x} outside curve domain")


def _find_crossover(lcm_curve: list[tuple[float, float]], hcm_curve: list[tuple[float, float]]):
    low = max(lcm_curve[0][0], hcm_curve[0][0])
    high = min(lcm_curve[-1][0], hcm_curve[-1][0])
    if high <= low:
        return None, low, high, float("nan"), float("nan")
    xs = sorted({low, high} | {x for x, _ in lcm_curve + hcm_curve if low < x < high})
    # diff(x) = P_HCM(x) - P_LCM(x)：低负载 > 0（LCM 更省电），高负载 < 0（HCM 更省电）
    diffs = {x: _interp_curve(hcm_curve, x) - _interp_curve(lcm_curve, x) for x in xs}
    crossing = None
    for a, b in pairwise(xs):
        da, db = diffs[a], diffs[b]
        if da == 0:
            crossing = a
            break
        if da * db < 0:
            crossing = a + (b - a) * (-da) / (db - da)
            break
    return crossing, low, high, min(diffs.values()), max(diffs.values())


def build_suite1_crossover(audit_rows: list[dict], sec_per_rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """合并已验真的 E5 四频段静态交叉数据与新增次信道隐蔽误包（secondary-per）数据，计算交叉点及 Bootstrap CI。"""
    suite1_rows: list[dict] = []
    if E5_CROSSOVER_SEEDS.is_file():
        with E5_CROSSOVER_SEEDS.open(encoding="utf-8", newline="") as f:
            e5_raw = [
                r for r in csv.DictReader(f)
                if r["sfu_id"] == "ALL" and r["direction"] == "BOTH" and r["ac"] == "ALL" and r["power_profile"] == "paper"
            ]
        # 用本次实跑的 audit_rows 对账验证完全一致
        e5_index = {(r["rf"], int(r["configured_load_per_ap_mbps"]), int(r["seed"]), r["policy"]): r for r in e5_raw}
        for check in audit_rows:
            key = (check["rf"], int(check["configured_load_per_ap_mbps"]), int(check["seed"]), check["policy"])
            ref = e5_index[key]
            require(
                abs(float(ref["power_w_per_ap"]) - check["power_w_per_ap"]) < 1e-6
                and abs(float(ref["goodput_mbps"]) - check["goodput_mbps"]) < 1e-6
                and abs(float(ref["mean_ms"]) - check["mean_delay_ms"]) < 1e-5,
                f"Suite 1 spot-check mismatch against E5 archive for {key}",
            )
        for r in e5_raw:
            suite1_rows.append({
                "rf": r["rf"],
                "configured_load_mbps": int(r["configured_load_per_ap_mbps"]),
                "seed": int(r["seed"]),
                "policy": r["policy"],
                "power_w_per_ap": round(float(r["power_w_per_ap"]), 8),
                "complete_energy_j": round(float(r["complete_uj"]) / 1e6, 8),
                "goodput_mbps": round(float(r["goodput_mbps"]), 6),
                "mean_delay_ms": round(float(r["mean_ms"]), 6),
                "dl_mean_mpdus_per_ppdu": round(float(r["dl_mean_mpdus_per_ppdu"] or 0.0), 4),
                "final_success_pct": round(float(r["final_success_pct"]), 4),
            })

    for r in sec_per_rows:
        suite1_rows.append({
            "rf": r["rf"],
            "configured_load_mbps": int(r["configured_load_per_ap_mbps"]),
            "seed": int(r["seed"]),
            "policy": r["policy"],
            "power_w_per_ap": r["power_w_per_ap"],
            "complete_energy_j": r["complete_energy_j"],
            "goodput_mbps": r["goodput_mbps"],
            "mean_delay_ms": r["mean_delay_ms"],
            "dl_mean_mpdus_per_ppdu": r["dl_mean_mpdus_per_ppdu"],
            "final_success_pct": r["final_success_pct"],
        })

    rf_labels = {
        "clear": "无干扰（基线）",
        "primary": "主信道强干扰（CCA 35%）",
        "wide": "宽带强干扰（CCA 35%）",
        "secondary": "次信道强干扰（CCA 35%）",
        "secondary-per": "次信道隐蔽误包（STA 低 SINR）",
    }
    crossings: list[dict] = []
    clear_cross_val = None

    for rf_key in ("clear", "primary", "wide", "secondary", "secondary-per"):
        sub = [r for r in suite1_rows if r["rf"] == rf_key]
        if not sub:
            continue
        loads = sorted({r["configured_load_mbps"] for r in sub})

        def curve_for(pol: str, seed_weights: dict[int, int] | None = None) -> list[tuple[float, float]]:
            pts = []
            for ld in loads:
                cells = [r for r in sub if r["policy"] == pol and r["configured_load_mbps"] == ld]
                if not cells:
                    continue
                if seed_weights is None:
                    gx = mean(c["goodput_mbps"] for c in cells)
                    py = mean(c["power_w_per_ap"] for c in cells)
                else:
                    total_w = sum(seed_weights.get(c["seed"], 0) for c in cells)
                    gx = sum(c["goodput_mbps"] * seed_weights.get(c["seed"], 0) for c in cells) / total_w
                    py = sum(c["power_w_per_ap"] * seed_weights.get(c["seed"], 0) for c in cells) / total_w
                pts.append((gx, py))
            return sorted(pts)

        lcm_c = curve_for(LCM)
        hcm_c = curve_for(HCM)
        cross, low, high, min_diff, max_diff = _find_crossover(lcm_c, hcm_c)
        if rf_key == "clear":
            clear_cross_val = cross

        # 1000 次配对种子重采样 Bootstrap 95% 置信区间
        rng = Random(f"ca-sdps-bootstrap:{rf_key}")
        boot_vals: list[float] = []
        seeds_present = sorted({r["seed"] for r in sub})
        for _ in range(1_000):
            picks = [rng.choice(seeds_present) for _ in seeds_present]
            weights = {s: picks.count(s) for s in seeds_present}
            bc, *_ = _find_crossover(curve_for(LCM, weights), curve_for(HCM, weights))
            if bc is not None:
                boot_vals.append(bc)
        boot_vals.sort()
        ci_lo = boot_vals[int(0.025 * len(boot_vals))] if boot_vals else None
        ci_hi = boot_vals[int(0.975 * len(boot_vals))] if boot_vals else None

        crossings.append({
            "rf": rf_key,
            "rf_label_zh": rf_labels[rf_key],
            "common_min_mbps": round(low, 4),
            "common_max_mbps": round(high, 4),
            "lcm_max_goodput_mbps": round(max(x for x, _ in lcm_c), 4),
            "hcm_max_goodput_mbps": round(max(x for x, _ in hcm_c), 4),
            "crossover_mbps": round(cross, 4) if cross is not None else "",
            "bootstrap_ci95_low": round(ci_lo, 4) if ci_lo is not None else "",
            "bootstrap_ci95_high": round(ci_hi, 4) if ci_hi is not None else "",
            "crossover_shift_mbps": round(cross - clear_cross_val, 4) if (cross is not None and clear_cross_val is not None) else "",
            "smallest_hcm_minus_lcm_w": round(min_diff, 6),
            "largest_hcm_minus_lcm_w": round(max_diff, 6),
        })

    return suite1_rows, crossings


def summarize_and_pair(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """按 (scenario, policy) 汇总三大核心指标均值与 95% CI，并计算 CA-SDPS 对各基线/消融项的配对统计。"""
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    by_scenario_seed: dict[tuple[str, int], dict[str, dict]] = defaultdict(dict)
    scenario_order: list[str] = []

    for r in rows:
        if r["scenario"] not in scenario_order:
            scenario_order.append(r["scenario"])
        grouped[r["scenario"], r["policy"]].append(r)
        by_scenario_seed[r["scenario"], r["seed"]][r["policy"]] = r

    # 严格核查同场景同种子下所有策略的业务输入与无线干扰时间线完全一致
    for (scen, seed), pol_map in by_scenario_seed.items():
        in_hashes = {v["input_sha256"] for v in pol_map.values()}
        rf_hashes = {v["rf_sha256"] for v in pol_map.values()}
        require(len(in_hashes) == 1 and len(rf_hashes) == 1, f"{scen}/{seed}: unpaired input or RF hash")

    summaries: list[dict] = []
    for (scen, pol), items in grouped.items():
        items = sorted(items, key=lambda x: x["seed"])
        sample = items[0]
        e_mean, e_ci = mean_ci95([x["complete_energy_j"] for x in items])
        p_mean, p_ci = mean_ci95([x["power_w_per_ap"] for x in items])
        g_mean, g_ci = mean_ci95([x["goodput_mbps"] for x in items])
        d_mean, d_ci = mean_ci95([x["mean_delay_ms"] for x in items])
        summaries.append({
            "suite": sample["suite"],
            "scenario": scen,
            "policy": pol,
            "power_profile": sample["power_profile"],
            "rf": sample["rf"],
            "duty_percent": sample["duty_percent"],
            "rf_intensity": sample["rf_intensity"],
            "sfus": sample["sfus"],
            "configured_load_per_ap_mbps": sample["configured_load_per_ap_mbps"],
            "n_seeds": len(items),
            "complete_energy_j_mean": round(e_mean, 6),
            "complete_energy_j_ci95": round(e_ci, 6),
            "power_w_per_ap_mean": round(p_mean, 6),
            "power_w_per_ap_ci95": round(p_ci, 6),
            "goodput_mbps_mean": round(g_mean, 6),
            "goodput_mbps_ci95": round(g_ci, 6),
            "mean_delay_ms_mean": round(d_mean, 6),
            "mean_delay_ms_ci95": round(d_ci, 6),
            "vo_mean_delay_ms_mean": round(mean(x["vo_mean_delay_ms"] for x in items), 6),
            "p95_delay_ms_mean": round(mean(x["p95_delay_ms"] for x in items), 6),
            "scan_energy_j_mean": round(mean(x["scan_uj"] / 1e6 for x in items), 6),
            "switches_mean": round(mean(x["switches_completed"] for x in items), 3),
            "hcm_pct_mean": round(mean(x["hcm_pct"] for x in items), 3),
            "backlog_mean": round(mean(x["backlog_window"] for x in items), 3),
            "ampdu_depth_mean": round(mean(x["dl_mean_mpdus_per_ppdu"] for x in items), 3),
            "capacity_requests_mean": round(mean(x["capacity_requests"] for x in items), 3),
            "economical_requests_mean": round(mean(x["economical_requests"] for x in items), 3),
            "final_success_pct_mean": round(mean(x["final_success_pct"] for x in items), 4),
        })

    paired: list[dict] = []
    for scen in scenario_order:
        seeds = sorted(seed for (s, seed) in by_scenario_seed if s == scen)
        first_map = by_scenario_seed[scen, seeds[0]]
        if CA_SDPS not in first_map:
            continue
        sample = first_map[CA_SDPS]
        for base_pol in (FIXED, HYST, LCM, HCM, CA_NO_CHANNEL, CA_NO_CAPACITY, CA_NO_RESIDENCY):
            if base_pol not in first_map:
                continue
            subj_list = [by_scenario_seed[scen, sd][CA_SDPS] for sd in seeds]
            base_list = [by_scenario_seed[scen, sd][base_pol] for sd in seeds]
            saving_j = [b["complete_energy_j"] - s["complete_energy_j"] for s, b in zip(subj_list, base_list)]
            saving_pct = [100.0 * (b["complete_energy_j"] - s["complete_energy_j"]) / b["complete_energy_j"]
                          for s, b in zip(subj_list, base_list)]
            gp_ret_pct = [100.0 * s["goodput_mbps"] / max(1e-9, b["goodput_mbps"])
                          for s, b in zip(subj_list, base_list)]
            final_ret_ok = all(
                s["delivered_final"] >= 0.99 * b["delivered_final"] and s["goodput_mbps"] >= 0.99 * b["goodput_mbps"]
                for s, b in zip(subj_list, base_list)
            )
            delay_delta = [s["mean_delay_ms"] - b["mean_delay_ms"] for s, b in zip(subj_list, base_list)]
            sp_mean, sp_ci = mean_ci95(saving_pct)
            dd_mean, dd_ci = mean_ci95(delay_delta)
            paired.append({
                "suite": sample["suite"],
                "scenario": scen,
                "power_profile": sample["power_profile"],
                "rf": sample["rf"],
                "duty_percent": sample["duty_percent"],
                "rf_intensity": sample["rf_intensity"],
                "sfus": sample["sfus"],
                "configured_load_per_ap_mbps": sample["configured_load_per_ap_mbps"],
                "subject_policy": CA_SDPS,
                "baseline_policy": base_pol,
                "n_seeds": len(seeds),
                "subject_energy_j": round(mean(s["complete_energy_j"] for s in subj_list), 6),
                "baseline_energy_j": round(mean(b["complete_energy_j"] for b in base_list), 6),
                "energy_saving_j_mean": round(mean(saving_j), 6),
                "energy_saving_pct_mean": round(sp_mean, 4),
                "energy_saving_pct_ci95": round(sp_ci, 4),
                "subject_goodput_mbps": round(mean(s["goodput_mbps"] for s in subj_list), 6),
                "baseline_goodput_mbps": round(mean(b["goodput_mbps"] for b in base_list), 6),
                "goodput_retention_pct_mean": round(mean(gp_ret_pct), 4),
                "valid_saving_99pct": final_ret_ok and sp_mean > 0,
                "subject_delay_ms": round(mean(s["mean_delay_ms"] for s in subj_list), 6),
                "baseline_delay_ms": round(mean(b["mean_delay_ms"] for b in base_list), 6),
                "delay_delta_ms_mean": round(dd_mean, 6),
                "delay_delta_ms_ci95": round(dd_ci, 6),
            })

    return summaries, paired


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("all", "01-crossover", "02-interference", "03-ablation", "04-joint"), default="all")
    parser.add_argument("--phase", choices=("pilot", "formal"), default="formal")
    parser.add_argument("--jar", type=Path, default=JAR)
    parser.add_argument("--work", type=Path, default=WORK_DIR)
    parser.add_argument("--output", type=Path, help="New experiment directory for final tables")
    parser.add_argument("--workers", type=int, default=min(12, os.cpu_count() or 4))
    parser.add_argument("--batch-size", type=int, default=20)
    args = parser.parse_args()

    if args.output is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S%f")
        root = args.work if args.phase == "pilot" else ROOT / "results"
        args.output = root / f"{stamp}-ca-sdps-{args.suite}"
    try:
        args.output.mkdir(parents=True)
    except FileExistsError:
        parser.error(f"Choose a new experiment directory: {args.output}")
    t0 = monotonic()
    args.work.mkdir(parents=True, exist_ok=True)

    seeds = FORMAL_SEEDS[:2] if args.phase == "pilot" else FORMAL_SEEDS
    scenarios = build_scenarios(args.suite)
    jobs: list[tuple[Scenario, int, str]] = [
        (scen, seed, pol)
        for scen in scenarios
        for seed in seeds
        for pol in scen.policies
    ]

    command = compile_trace_runner(args.jar, args.work)
    batches = [
        (jobs[i:i + args.batch_size], command, args.work)
        for i in range(0, len(jobs), args.batch_size)
    ]

    print(f"Running {len(jobs)} audited Java simulations across {len(batches)} JVM batches (workers={args.workers})...", flush=True)
    all_rows: list[dict] = []
    completed = 0
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for batch_out in pool.map(evaluate_batch, batches):
            all_rows.extend(batch_out)
            completed += len(batch_out)
            if completed % 400 < args.batch_size or completed == len(jobs):
                print(f"  Progress: {completed}/{len(jobs)} runs verified ({monotonic() - t0:.1f}s)", flush=True)

    # 实验一（静态交叉漂移）数据归并与交叉点测定
    if args.suite in ("all", "01-crossover"):
        audit_rows = [r for r in all_rows if r["suite"] == "01-crossover-audit"]
        sec_per_rows = [r for r in all_rows if r["suite"] == "01-crossover"]
        s1_seeds, s1_crossings = build_suite1_crossover(audit_rows, sec_per_rows)
        write_csv(args.output / "suite1-crossover-seeds.csv", tuple(s1_seeds[0].keys()), s1_seeds)
        write_csv(args.output / "suite1-crossings.csv", CROSSING_COLUMNS, s1_crossings)
        print("Suite 1 static crossovers:", flush=True)
        for c in s1_crossings:
            print(f"  {c['rf']:14s}: crossover={c['crossover_mbps']} Mb/s "
                  f"(CI95=[{c['bootstrap_ci95_low']}, {c['bootstrap_ci95_high']}], shift={c['crossover_shift_mbps']})", flush=True)

    # 实验二～四在线策略与消融数据汇总
    online_rows = [r for r in all_rows if r["suite"] in ("02-interference", "03-ablation", "04-joint")]
    if online_rows:
        summaries, paired = summarize_and_pair(online_rows)
        write_csv(args.output / "ca-sdps-seeds.csv", SEED_COLUMNS, online_rows)
        write_csv(args.output / "ca-sdps-summary.csv", SUMMARY_COLUMNS, summaries)
        write_csv(args.output / "ca-sdps-paired.csv", PAIRED_COLUMNS, paired)

    manifest = {
        "suite": args.suite,
        "phase": args.phase,
        "seeds": list(seeds),
        "total_java_runs": len(jobs),
        "wall_seconds": round(monotonic() - t0, 2),
        "jar_sha256": sha256(args.jar.read_bytes()).hexdigest(),
    }
    (args.output / "experiment-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Done: {len(jobs)} runs verified and exported to {args.output} in {monotonic() - t0:.1f}s.", flush=True)


if __name__ == "__main__":
    main()
