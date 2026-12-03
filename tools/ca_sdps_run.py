"""并行执行 CA-SDPS 四组实验，逐包/逐瓦对账并输出三大核心评价指标统计表。"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from decimal import Decimal
from dataclasses import replace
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
    PAPER_INTERVAL_US,
    PAPER_PACKET_BYTES,
    PAPER_VARIANTS,
    POWERS,
    Scenario,
    build_scenarios,
    build_properties,
    interference_pulses,
    packet_fixture,
)
from ca_sdps_timeline import audit_timeline
from pon_experiment_io import ROOT, create_experiment_directory, require, write_csv
from run_b4_ap_switch import STATES, by_summary, trace_durations, watts_times_ns
from verify_c1_ap_observation import time_ns, write_properties
from verify_c2b1_sinr_per import parse_trace
from verify_c_phase import endpoint_state, events, packet_inputs
from verify_d1_mode_control import INITIAL, JAR, audit_switches

WORK_DIR = ROOT / "target/ca-sdps"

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
    "window_energy_j", "drain_energy_j", "own_complete_energy_j", "alignment_energy_j",
    "own_settlement_ns", "common_settlement_ns", "drain_limit_us", "radio_uj", "scan_uj", "drain_uj", "switch_energy_uj",
    "generated", "delivered_window", "delivered_final", "dropped_final", "unsettled_final", "backlog_window",
    "final_success_pct", "delivered_final_bits", "vo_mean_delay_ms", "p95_delay_ms",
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
    "lcm_intercept_w", "lcm_slope_w_per_mbps", "lcm_r2",
    "hcm_intercept_w", "hcm_slope_w_per_mbps", "hcm_r2", "supported_in_common_range",
)

PAPER_SEED_COLUMNS = (
    "config_variant", "ack_rate_mbps", "ampdu_max_mpdus", "ampdu_max_bytes",
    "arrival_mode", "packet_bytes", "interval_us", "nominal_load_mbps",
    "seed", "policy", "window_us",
    "goodput_mbps", "power_w_per_ap", "complete_energy_j", "window_energy_j", "drain_energy_j",
    "mean_delay_ms", "p95_delay_ms",
    "idle_pct", "tx_pct", "rx_pct", "dl_mean_mpdus_per_ppdu",
    "generated", "delivered_window", "delivered_final", "backlog_window", "dropped_final",
    "input_sha256",
)

PAPER_FIT_COLUMNS = (
    "config_variant", "variant_label_zh", "arrival_mode", "ack_rate_mbps", "ampdu_max_mpdus", "fit_scope",
    "n_lcm", "n_hcm", "common_min_mbps", "common_max_mbps", "lcm_max_goodput_mbps", "hcm_max_goodput_mbps",
    "lcm_intercept_w", "lcm_slope_w_per_mbps", "lcm_r2",
    "hcm_intercept_w", "hcm_slope_w_per_mbps", "hcm_r2",
    "crossover_mbps", "supported_in_common_range",
    "seed_min_mbps", "seed_max_mbps", "bootstrap_ci95_low", "bootstrap_ci95_high",
)

PAPER_SIZE_COLUMNS = (
    "config_variant", "arrival_mode", "ack_rate_mbps", "ampdu_max_mpdus", "packet_bytes",
    "n_intervals", "unsaturated_intervals",
    "min_goodput_mbps", "lcm_max_goodput_mbps", "hcm_max_goodput_mbps",
    "lcm_mean_ampdu", "hcm_mean_ampdu", "lcm_mean_rx_pct", "hcm_mean_rx_pct",
    "interp_crossover_mbps", "ols_crossover_mbps", "within_observed_range",
    "lcm_intercept_w", "lcm_slope_w_per_mbps", "hcm_intercept_w", "hcm_slope_w_per_mbps",
)

TCONT_BY_AC = {
    "VO": "T-CONT 1",
    "VI": "T-CONT 2",
    "BE": "T-CONT 3",
    "BK": "T-CONT 4",
}

JOINT_AC_SEED_COLUMNS = (
    "suite", "scenario", "seed", "policy", "power_profile", "rf", "sfus", "configured_load_per_ap_mbps",
    "direction", "ac", "tcont_type",
    "generated_packets", "delivered_packets", "delivery_pct",
    "mean_e2e_delay_ms", "p95_e2e_delay_ms", "p99_e2e_delay_ms",
    "mean_wireless_delay_ms", "mean_optical_delay_ms",
)

JOINT_AC_SUMMARY_COLUMNS = (
    "suite", "scenario", "policy", "power_profile", "rf", "sfus", "configured_load_per_ap_mbps",
    "direction", "ac", "tcont_type", "n_seeds",
    "delivered_packets_mean", "delivery_pct_mean",
    "mean_e2e_delay_ms_mean", "mean_e2e_delay_ms_ci95",
    "p95_e2e_delay_ms_mean", "p95_e2e_delay_ms_ci95",
    "p99_e2e_delay_ms_mean",
    "mean_wireless_delay_ms_mean", "mean_wireless_delay_ms_ci95",
    "mean_optical_delay_ms_mean", "mean_optical_delay_ms_ci95",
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


def retains_service(subject: dict, baseline: dict) -> bool:
    """最终交付位数和固定窗口内吞吐都至少保留基线的 99%。"""
    return (subject["delivered_final_bits"] >= 0.99 * baseline["delivered_final_bits"]
            and subject["goodput_mbps"] >= 0.99 * baseline["goodput_mbps"])


def compile_trace_runner(jar: Path, work: Path, *, observations: bool = False) -> list[str]:
    classes = work / "classes"
    classes.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["javac", "-encoding", "UTF-8", "-cp", str(jar), "-d", str(classes), str(ROOT / "tools/java/CaTrace.java")],
        check=True,
    )
    command = ["java", "-Xmx1024m", "-cp", os.pathsep.join((str(jar), str(classes))), "CaTrace"]
    return command + ["--observe"] if observations else command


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
            "idle_ns": durations["idle_ns"],
            "tx_ns": durations["tx_ns"],
            "rx_ns": durations["rx_ns"],
        }

    net_summary = by_summary(rows, "WIFI_AP_ENERGY_NETWORK")
    require(
        sum(v["radio_uj"] for v in per_sfu.values()) == Decimal(net_summary["total_energy_uj"]),
        f"{name}: network radio energy mismatch",
    )
    totals = {k: sum(v[k] for v in per_sfu.values()) for k in next(iter(per_sfu.values()))}
    return totals


class DrainTimeout(ValueError):
    pass


def evaluate_batch(batch_spec: tuple[list[tuple[Scenario, int, str]], list[str], Path]) -> list[dict]:
    items, command, work_root = batch_spec
    signature = (repr(items).encode() + Path(__file__).read_bytes()
                 + (ROOT / "tools/ca_sdps_design.py").read_bytes()
                 + (ROOT / "tools/ca_sdps_timeline.py").read_bytes()
                 + (ROOT / "tools/java/CaTrace.java").read_bytes()
                 + repr(command[4:]).encode()
                 + Path(command[3].split(os.pathsep)[0]).read_bytes())
    cache = work_root / "verified-batches" / (sha256(signature).hexdigest() + ".json")
    if cache.is_file():
        return json.loads(cache.read_text(encoding="utf-8"))
    while True:
        try:
            result = _evaluate_batch((items, command, work_root))
            cache.parent.mkdir(parents=True, exist_ok=True)
            temporary = cache.with_suffix(".tmp")
            temporary.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            temporary.replace(cache)
            return result
        except DrainTimeout:
            if max(s.drain_guard_us for s, _, _ in items) >= 5_200_000:
                raise
            # 整个配对组一起延长，所有策略仍共用相同业务与干扰环境。
            items = [(replace(s, drain_guard_us=s.drain_guard_us * 2), seed, policy)
                     for s, seed, policy in items]


def _evaluate_batch(batch_spec: tuple[list[tuple[Scenario, int, str]], list[str], Path]) -> list[dict]:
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

    # 一批包含同场景同种子的全部策略；先确定业务交换的共同结算时刻。
    own_ends: dict[str, int] = {}
    common_ends: dict[tuple[str, int], int] = {}
    for scenario, seed, policy, run_id, settings, pulses, cfg_path, log_path, keep_files in prepared:
        rows = parse_trace(log_path.read_text(encoding="utf-8"))
        business_ids = set(packet_inputs(rows, settings))
        terminal = [time_ns(r) for r in rows if r.get("packet_id") in business_ids and r.get("event") in
                    ("DELIVERED", "WIFI_RETRY_LIMIT_DROP", "WIFI_COLLISION_DROP", "WIFI_MAC_SUCCESS")]
        own = max(scenario.window_us * 1_000, *terminal)
        if own > scenario.drain_limit_us * 1_000:
            raise DrainTimeout(f"{run_id}: drain timeout at {scenario.drain_limit_us} us")
        own_ends[run_id] = own
        key = scenario.name, seed
        common_ends[key] = max(common_ends.get(key, 0), own)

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
        if unsettled:
            raise DrainTimeout(f"{run_id}: {len(unsettled)} unsettled packets")

        delivery, drops, _ = endpoint_state(run_id, rows, packets)
        require(len(packets) == len(delivery) + len(drops), f"{run_id}: packet conservation violated")

        initial = {r["sfu_id"]: r["current_mode"] for r in events(rows, INITIAL)}
        switches = audit_switches(run_id, rows, settings, end_ns)
        own_ns = own_ends[run_id]
        common_ns = common_ends[scenario.name, seed]
        own_energy = account_energy(run_id, rows, initial, end_ns, own_ns, switches, settings, scenario.power)
        energy = account_energy(run_id, rows, initial, end_ns, common_ns, switches, settings, scenario.power)

        # 统计三大核心指标
        window_bits = sum(packets[p][1] * 8 for p, t_del in delivery.items() if t_del < end_ns)
        final_bits = sum(packets[p][1] * 8 for p in delivery)
        goodput_mbps = window_bits * 1_000.0 / end_ns
        all_delays_ms = [(delivery[p] - packets[p][0]) / 1e6 for p in delivery]
        vo_delays_ms = [(delivery[p] - packets[p][0]) / 1e6 for p in delivery if packets[p][2] == "VO"]
        mean_delay_ms = mean(all_delays_ms) if all_delays_ms else 0.0
        vo_mean_delay_ms = mean(vo_delays_ms) if vo_delays_ms else 0.0
        p95_delay_ms = quantile(all_delays_ms, 0.95)

        delivered_win = sum(t_del < end_ns for t_del in delivery.values())
        dropped_win = sum(t_drop < end_ns for t_drop in drops.values())
        backlog_win = len(packets) - delivered_win - dropped_win

        # 统计下行平均 A-MPDU 聚合深度
        dl_packets = {p for p, info in packets.items() if info[3] == "DL"}
        dl_ppdu_keys = set()
        dl_mpdu_attempts = 0
        for r in events(rows, "WIFI_MAC_ATTEMPT"):
            if r["packet_id"] in dl_packets and time_ns(r) < end_ns:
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

        row_out = {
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
            "own_complete_energy_j": round(float(own_energy["complete_uj"]) / 1e6, 8),
            "alignment_energy_j": round(float(energy["complete_uj"] - own_energy["complete_uj"]) / 1e6, 8),
            "own_settlement_ns": own_ns,
            "common_settlement_ns": common_ns,
            "drain_limit_us": scenario.drain_limit_us,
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
            "delivered_final_bits": final_bits,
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
        }
        if scenario.suite in ("01-crossover", "05-paper-crossover"):
            total_ns = end_ns * scenario.sfus
            row_out.update({
                "config_variant": scenario.config_variant,
                "ack_rate_mbps": scenario.ack_rate_mbps,
                "ampdu_max_mpdus": scenario.ampdu_max_mpdus,
                "ampdu_max_bytes": scenario.ampdu_max_bytes,
                "arrival_mode": scenario.arrival_mode,
                "packet_bytes": scenario.packet_bytes,
                "interval_us": scenario.interval_us,
                "nominal_load_mbps": scenario.per_ap_mbps,
                "idle_pct": round(100.0 * int(energy["idle_ns"]) / total_ns, 4),
                "tx_pct": round(100.0 * int(energy["tx_ns"]) / total_ns, 4),
                "rx_pct": round(100.0 * int(energy["rx_ns"]) / total_ns, 4),
            })
        if scenario.collect_timeline:
            require(scenario.sfus == 1 and scenario.uplink_share == 0, f"{run_id}: timeline requires single-AP DL")
            row_out.update(audit_timeline(rows, row_out, packets, delivery, drops, initial["1"],
                                          switches["1"], int(settings["wifi.ap.control.period.us"]) * 1_000))
        if scenario.suite == "04-joint" and scenario.uplink_share > 0:
            sfu_arrivals = {r["packet_id"]: time_ns(r) for r in events(rows, "ARRIVAL") if r.get("node") == "SFU"}
            tcont_enqueues = {r["packet_id"]: int(r["time_ns"]) for r in events(rows, "TCONT_ENQUEUE")}
            per_pkt_split: dict[str, tuple[float, float, float]] = {}
            for p, t_del in delivery.items():
                t0, _, _, p_dir, _, _ = packets[p]
                if p_dir == "DL":
                    t_mid = sfu_arrivals[p]
                    opt_ns, wifi_ns = t_mid - t0, t_del - t_mid
                else:
                    t_mid = tcont_enqueues[p]
                    wifi_ns, opt_ns = t_mid - t0, t_del - t_mid
                require(
                    opt_ns >= 0 and wifi_ns >= 0 and opt_ns + wifi_ns == t_del - t0,
                    f"{run_id}: optical/wireless delay conservation failed on packet {p}",
                )
                per_pkt_split[p] = ((t_del - t0) / 1e6, wifi_ns / 1e6, opt_ns / 1e6)

            ac_breakdown: list[dict] = []
            for dir_key in ("BOTH", "DL", "UL"):
                for ac_key in ("VO", "VI", "BE", "BK"):
                    gen_ids = [
                        p for p, info in packets.items()
                        if info[2] == ac_key and (dir_key == "BOTH" or info[3] == dir_key)
                    ]
                    del_splits = [per_pkt_split[p] for p in gen_ids if p in per_pkt_split]
                    e2e_vals = [x[0] for x in del_splits]
                    wifi_vals = [x[1] for x in del_splits]
                    opt_vals = [x[2] for x in del_splits]
                    ac_breakdown.append({
                        "suite": scenario.suite,
                        "scenario": scenario.name,
                        "seed": seed,
                        "policy": policy,
                        "power_profile": scenario.power,
                        "rf": scenario.rf,
                        "sfus": scenario.sfus,
                        "configured_load_per_ap_mbps": scenario.per_ap_mbps,
                        "direction": dir_key,
                        "ac": ac_key,
                        "tcont_type": TCONT_BY_AC[ac_key],
                        "generated_packets": len(gen_ids),
                        "delivered_packets": len(del_splits),
                        "delivery_pct": round(100.0 * len(del_splits) / max(1, len(gen_ids)), 4),
                        "mean_e2e_delay_ms": round(mean(e2e_vals), 6) if e2e_vals else 0.0,
                        "p95_e2e_delay_ms": round(quantile(e2e_vals, 0.95), 6) if e2e_vals else 0.0,
                        "p99_e2e_delay_ms": round(quantile(e2e_vals, 0.99), 6) if e2e_vals else 0.0,
                        "mean_wireless_delay_ms": round(mean(wifi_vals), 6) if wifi_vals else 0.0,
                        "mean_optical_delay_ms": round(mean(opt_vals), 6) if opt_vals else 0.0,
                    })
            row_out["_joint_ac_rows"] = ac_breakdown
        results.append(row_out)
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
    if crossing is None and diffs[high] == 0:
        crossing = high
    return crossing, low, high, min(diffs.values()), max(diffs.values())


def build_suite1_crossover(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """按分包长泊松网格的全点 OLS 口径计算干扰交点。"""
    suite1_rows = [{
        "rf": r["rf"],
        "packet_bytes": int(r["packet_bytes"]),
        "interval_us": int(r["interval_us"]),
        "configured_load_mbps": float(r["configured_load_per_ap_mbps"]),
        "seed": int(r["seed"]),
        "policy": r["policy"],
        "power_w_per_ap": float(r["power_w_per_ap"]),
        "complete_energy_j": float(r["complete_energy_j"]),
        "goodput_mbps": float(r["goodput_mbps"]),
        "mean_delay_ms": float(r["mean_delay_ms"]),
        "dl_mean_mpdus_per_ppdu": float(r["dl_mean_mpdus_per_ppdu"]),
        "final_success_pct": float(r["final_success_pct"]),
        "input_sha256": r["input_sha256"],
        "rf_sha256": r["rf_sha256"],
    } for r in rows]

    rf_labels = {
        "clear": "无干扰（基线）",
        "primary": "主信道强干扰（CCA 35%）",
        "wide": "宽带强干扰（CCA 35%）",
        "secondary": "次信道强干扰（CCA 35%）",
        "secondary-per": "次信道隐蔽误包（STA 低 SINR）",
    }
    crossings = []
    clear_cross_val = None
    for rf_key in ("clear", "primary", "wide", "secondary", "secondary-per"):
        sub = [r for r in suite1_rows if r["rf"] == rf_key]
        if not sub:
            continue
        paired: dict[tuple[int, int, int], dict[str, dict]] = defaultdict(dict)
        by_grid: dict[tuple[int, int], list[dict]] = defaultdict(list)
        for r in sub:
            cell = (r["packet_bytes"], r["interval_us"], r["seed"])
            require(r["policy"] not in paired[cell], f"Duplicate crossover cell {rf_key}/{cell}")
            paired[cell][r["policy"]] = r
            by_grid[cell[:2]].append(r)
        for cell, pol_map in paired.items():
            require(set(pol_map) == {LCM, HCM} and pol_map[LCM]["input_sha256"] == pol_map[HCM]["input_sha256"]
                    and pol_map[LCM]["rf_sha256"] == pol_map[HCM]["rf_sha256"],
                    f"Unpaired crossover cell {rf_key}/{cell}")
        grid_keys = sorted(by_grid)
        require(len(grid_keys) == len(PAPER_PACKET_BYTES) * len(PAPER_INTERVAL_US),
                f"Incomplete crossover grid for {rf_key}")

        def points(items: list[dict], policy: str) -> list[tuple[float, float]]:
            return [(r["goodput_mbps"], r["power_w_per_ap"]) for r in items if r["policy"] == policy]

        lcm_pts, hcm_pts = points(sub, LCM), points(sub, HCM)
        cross, lcm_fit, hcm_fit = _ols_intersection(lcm_pts, hcm_pts)
        require(lcm_fit is not None and hcm_fit is not None and cross is not None,
                f"No OLS crossover for {rf_key}")
        low = max(min(x for x, _ in lcm_pts), min(x for x, _ in hcm_pts))
        high = min(max(x for x, _ in lcm_pts), max(x for x, _ in hcm_pts))
        if rf_key == "clear":
            clear_cross_val = cross
        # 与论文交点复现一致：整群重抽 (包长, 间隔) 网格，保留该格的所有种子与两策略。
        rng = Random(f"paper-bootstrap:{rf_key}:all_points")
        boot_vals = []
        for _ in range(1_000):
            picked = [r for _ in grid_keys for r in by_grid[rng.choice(grid_keys)]]
            bc, _, _ = _ols_intersection(points(picked, LCM), points(picked, HCM))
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
            "lcm_max_goodput_mbps": round(max(x for x, _ in lcm_pts), 4),
            "hcm_max_goodput_mbps": round(max(x for x, _ in hcm_pts), 4),
            "crossover_mbps": round(cross, 4),
            "bootstrap_ci95_low": round(ci_lo, 4) if ci_lo is not None else "",
            "bootstrap_ci95_high": round(ci_hi, 4) if ci_hi is not None else "",
            "crossover_shift_mbps": round(cross - clear_cross_val, 4) if (cross is not None and clear_cross_val is not None) else "",
            "lcm_intercept_w": round(lcm_fit[0], 6),
            "lcm_slope_w_per_mbps": round(lcm_fit[1], 6),
            "lcm_r2": round(lcm_fit[2], 6),
            "hcm_intercept_w": round(hcm_fit[0], 6),
            "hcm_slope_w_per_mbps": round(hcm_fit[1], 6),
            "hcm_r2": round(hcm_fit[2], 6),
            "supported_in_common_range": low <= cross <= high,
        })
    return suite1_rows, crossings


def _fit_ols(points: list[tuple[float, float]]) -> tuple[float, float, float] | None:
    """最小二乘线性回归 y = a + b * x，返回 (intercept, slope, r2)。"""
    if len(points) < 2:
        return None
    mx = math.fsum(x for x, _ in points) / len(points)
    my = math.fsum(y for _, y in points) / len(points)
    sxx = math.fsum((x - mx) ** 2 for x, _ in points)
    if sxx <= 1e-12:
        return None
    slope = math.fsum((x - mx) * (y - my) for x, y in points) / sxx
    intercept = my - slope * mx
    ss_res = math.fsum((y - (intercept + slope * x)) ** 2 for x, y in points)
    ss_tot = math.fsum((y - my) ** 2 for _, y in points)
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 1.0
    return intercept, slope, r2


def _ols_intersection(lcm_pts: list[tuple[float, float]], hcm_pts: list[tuple[float, float]]):
    lcm_fit = _fit_ols(lcm_pts)
    hcm_fit = _fit_ols(hcm_pts)
    if lcm_fit is None or hcm_fit is None:
        return None, lcm_fit, hcm_fit
    denom = lcm_fit[1] - hcm_fit[1]
    if abs(denom) <= 1e-12:
        return None, lcm_fit, hcm_fit
    return (hcm_fit[0] - lcm_fit[0]) / denom, lcm_fit, hcm_fit


def build_suite5_paper_crossover(audit_rows: list[dict], paper_rows: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """用当前模拟器重跑无干扰参考，再对论文式多包长扫描做回归。"""
    e5_clear = [r for r in audit_rows if r["rf"] == "clear"]
    require(e5_clear and {r["policy"] for r in e5_clear} == {LCM, HCM},
            "Suite 5 requires paired current-model clear-channel reference runs")

    # 核查每个 (variant, size, interval, seed) 的静态两档输入哈希严格一致
    paired_cells: dict[tuple[str, int, int, int], dict[str, dict]] = defaultdict(dict)
    for r in paper_rows:
        cell_key = (r["config_variant"], int(r["packet_bytes"]), int(r["interval_us"]), int(r["seed"]))
        require(r["policy"] not in paired_cells[cell_key], f"Duplicate paper crossover cell {cell_key}/{r['policy']}")
        paired_cells[cell_key][r["policy"]] = r
    for cell_key, pol_map in paired_cells.items():
        require(
            set(pol_map.keys()) == {LCM, HCM}
            and pol_map[LCM]["input_sha256"] == pol_map[HCM]["input_sha256"],
            f"Unpaired or mismatched input in {cell_key}",
        )

    seed_table = sorted(
        ({col: r[col] for col in PAPER_SEED_COLUMNS} for r in paper_rows),
        key=lambda x: (x["config_variant"], x["packet_bytes"], x["interval_us"], x["seed"], x["policy"]),
    )

    variant_labels = {
        "ba24-mpdu8": "BA 24 Mb/s + A-MPDU≤8（周期到达，默认 MAC）",
        "ba24-mpdu8-poisson": "BA 24 Mb/s + A-MPDU≤8（泊松到达，多包长）",
        "ba24-agg64": "BA 24 Mb/s + A-MPDU≤64 (64 KB，周期到达)",
        "ba6-mpdu8": "BA 6 Mb/s + A-MPDU≤8（周期到达）",
        "ba6-agg64": "BA 6 Mb/s + A-MPDU≤64 (64 KB，周期到达)",
    }

    fit_rows: list[dict] = []
    # 用当前模拟器独立重跑的 1500B 泊松无干扰参考行。
    if e5_clear:
        loads = sorted({int(r["configured_load_per_ap_mbps"]) for r in e5_clear})
        lcm_mean = sorted(
            (mean(float(c["goodput_mbps"]) for c in e5_clear if c["policy"] == LCM and int(c["configured_load_per_ap_mbps"]) == ld),
             mean(float(c["power_w_per_ap"]) for c in e5_clear if c["policy"] == LCM and int(c["configured_load_per_ap_mbps"]) == ld))
            for ld in loads
        )
        hcm_mean = sorted(
            (mean(float(c["goodput_mbps"]) for c in e5_clear if c["policy"] == HCM and int(c["configured_load_per_ap_mbps"]) == ld),
             mean(float(c["power_w_per_ap"]) for c in e5_clear if c["policy"] == HCM and int(c["configured_load_per_ap_mbps"]) == ld))
            for ld in loads
        )
        interp_x, low, high, _, _ = _find_crossover(lcm_mean, hcm_mean)
        e5_unsat_lcm = [(float(r["goodput_mbps"]), float(r["power_w_per_ap"]))
                        for r in e5_clear if r["policy"] == LCM and int(r["configured_load_per_ap_mbps"]) <= 60]
        e5_unsat_hcm = [(float(r["goodput_mbps"]), float(r["power_w_per_ap"]))
                        for r in e5_clear if r["policy"] == HCM and int(r["configured_load_per_ap_mbps"]) <= 60]
        ols_x, l_fit, h_fit = _ols_intersection(e5_unsat_lcm, e5_unsat_hcm)
        for scope_name, cross_val in (("e5_interp_mean", interp_x), ("e5_ols_le_60", ols_x)):
            if l_fit and h_fit and cross_val is not None:
                fit_rows.append({
                    "config_variant": "e5-poisson-1500b",
                    "variant_label_zh": "当前模型参考：1500 B 泊松（BA 24M, A-MPDU≤8）",
                    "arrival_mode": "poisson",
                    "ack_rate_mbps": 24,
                    "ampdu_max_mpdus": 8,
                    "fit_scope": scope_name,
                    "n_lcm": len(e5_unsat_lcm),
                    "n_hcm": len(e5_unsat_hcm),
                    "common_min_mbps": round(low, 4),
                    "common_max_mbps": round(high, 4),
                    "lcm_max_goodput_mbps": round(max(x for x, _ in lcm_mean), 4),
                    "hcm_max_goodput_mbps": round(max(x for x, _ in hcm_mean), 4),
                    "lcm_intercept_w": round(l_fit[0], 6),
                    "lcm_slope_w_per_mbps": round(l_fit[1], 6),
                    "lcm_r2": round(l_fit[2], 6),
                    "hcm_intercept_w": round(h_fit[0], 6),
                    "hcm_slope_w_per_mbps": round(h_fit[1], 6),
                    "hcm_r2": round(h_fit[2], 6),
                    "crossover_mbps": round(cross_val, 4),
                    "supported_in_common_range": True,
                    "seed_min_mbps": "",
                    "seed_max_mbps": "",
                    "bootstrap_ci95_low": "",
                    "bootstrap_ci95_high": "",
                })

    def is_pair_unsaturated(pair_map: dict[str, dict]) -> bool:
        l_row, h_row = pair_map[LCM], pair_map[HCM]
        nom = float(l_row["nominal_load_mbps"])
        max_Flight = max(2, int(0.01 * int(l_row["generated"])))
        return (
            l_row["backlog_window"] <= max_Flight and h_row["backlog_window"] <= max_Flight
            and l_row["dropped_final"] == 0 and h_row["dropped_final"] == 0
            and abs(l_row["goodput_mbps"] - h_row["goodput_mbps"]) <= max(0.5, 0.015 * nom)
        )

    size_rows: list[dict] = []
    for variant_key, arr_mode, ack_rate, max_mpdus, _ in PAPER_VARIANTS:
        v_rows = [r for r in paper_rows if r["config_variant"] == variant_key]
        if not v_rows:
            continue
        seeds_present = sorted({int(r["seed"]) for r in v_rows})
        grid_keys = sorted({(int(r["packet_bytes"]), int(r["interval_us"])) for r in v_rows})

        def select_scope(scope: str, subset_rows: list[dict]) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
            if scope == "all_points":
                l_pts = [(r["goodput_mbps"], r["power_w_per_ap"]) for r in subset_rows if r["policy"] == LCM]
                h_pts = [(r["goodput_mbps"], r["power_w_per_ap"]) for r in subset_rows if r["policy"] == HCM]
                return l_pts, h_pts
            if scope == "goodput_le_80":
                l_pts = [(r["goodput_mbps"], r["power_w_per_ap"]) for r in subset_rows if r["policy"] == LCM and r["goodput_mbps"] <= 80.0]
                h_pts = [(r["goodput_mbps"], r["power_w_per_ap"]) for r in subset_rows if r["policy"] == HCM and r["goodput_mbps"] <= 80.0]
                return l_pts, h_pts
            # paired_unsaturated
            l_pts, h_pts = [], []
            by_cell: dict[tuple[int, int, int], dict[str, dict]] = defaultdict(dict)
            for r in subset_rows:
                by_cell[int(r["packet_bytes"]), int(r["interval_us"]), int(r["seed"])][r["policy"]] = r
            for pm in by_cell.values():
                if len(pm) == 2 and is_pair_unsaturated(pm):
                    l_pts.append((pm[LCM]["goodput_mbps"], pm[LCM]["power_w_per_ap"]))
                    h_pts.append((pm[HCM]["goodput_mbps"], pm[HCM]["power_w_per_ap"]))
            return l_pts, h_pts

        for scope in ("all_points", "goodput_le_80", "paired_unsaturated"):
            l_pts, h_pts = select_scope(scope, v_rows)
            cross, l_fit, h_fit = _ols_intersection(l_pts, h_pts)
            if l_fit is None or h_fit is None:
                continue
            low = max(min(x for x, _ in l_pts), min(x for x, _ in h_pts))
            high = min(max(x for x, _ in l_pts), max(x for x, _ in h_pts))
            supported = cross is not None and low <= cross <= high

            seed_crosses = []
            for sd in seeds_present:
                sl, sh = select_scope(scope, [r for r in v_rows if int(r["seed"]) == sd])
                sc, _, _ = _ols_intersection(sl, sh)
                if sc is not None:
                    seed_crosses.append(sc)

            # 对 (packet_bytes, interval_us) 网格单元做 1000 次整群重采样，量化网格抽样置信区间
            by_grid: dict[tuple[int, int], list[dict]] = defaultdict(list)
            for r in v_rows:
                by_grid[int(r["packet_bytes"]), int(r["interval_us"])].append(r)
            rng = Random(f"paper-bootstrap:{variant_key}:{scope}")
            boot_vals: list[float] = []
            for _ in range(1_000):
                picked_rows: list[dict] = []
                for _ in grid_keys:
                    gk = rng.choice(grid_keys)
                    picked_rows.extend(by_grid[gk])
                bl, bh = select_scope(scope, picked_rows)
                bc, _, _ = _ols_intersection(bl, bh)
                if bc is not None:
                    boot_vals.append(bc)
            boot_vals.sort()
            ci_lo = boot_vals[int(0.025 * len(boot_vals))] if boot_vals else None
            ci_hi = boot_vals[int(0.975 * len(boot_vals))] if boot_vals else None

            fit_rows.append({
                "config_variant": variant_key,
                "variant_label_zh": variant_labels[variant_key],
                "arrival_mode": arr_mode,
                "ack_rate_mbps": ack_rate,
                "ampdu_max_mpdus": max_mpdus,
                "fit_scope": scope,
                "n_lcm": len(l_pts),
                "n_hcm": len(h_pts),
                "common_min_mbps": round(low, 4),
                "common_max_mbps": round(high, 4),
                "lcm_max_goodput_mbps": round(max(x for x, _ in l_pts), 4),
                "hcm_max_goodput_mbps": round(max(x for x, _ in h_pts), 4),
                "lcm_intercept_w": round(l_fit[0], 6),
                "lcm_slope_w_per_mbps": round(l_fit[1], 6),
                "lcm_r2": round(l_fit[2], 6),
                "hcm_intercept_w": round(h_fit[0], 6),
                "hcm_slope_w_per_mbps": round(h_fit[1], 6),
                "hcm_r2": round(h_fit[2], 6),
                "crossover_mbps": round(cross, 4) if cross is not None else "",
                "supported_in_common_range": supported,
                "seed_min_mbps": round(min(seed_crosses), 4) if seed_crosses else "",
                "seed_max_mbps": round(max(seed_crosses), 4) if seed_crosses else "",
                "bootstrap_ci95_low": round(ci_lo, 4) if ci_lo is not None else "",
                "bootstrap_ci95_high": round(ci_hi, 4) if ci_hi is not None else "",
            })

        # 按单一包长分别求插值交点与未饱和 OLS 交点
        for pkt_bytes in PAPER_PACKET_BYTES:
            s_rows = [r for r in v_rows if int(r["packet_bytes"]) == pkt_bytes]
            ipis = sorted({int(r["interval_us"]) for r in s_rows})
            lcm_curve, hcm_curve = [], []
            for ipi in ipis:
                lc = [r for r in s_rows if r["policy"] == LCM and int(r["interval_us"]) == ipi]
                hc = [r for r in s_rows if r["policy"] == HCM and int(r["interval_us"]) == ipi]
                lcm_curve.append((mean(x["goodput_mbps"] for x in lc), mean(x["power_w_per_ap"] for x in lc)))
                hcm_curve.append((mean(x["goodput_mbps"] for x in hc), mean(x["power_w_per_ap"] for x in hc)))
            lcm_curve.sort()
            hcm_curve.sort()
            interp_c, s_low, s_high, _, _ = _find_crossover(lcm_curve, hcm_curve)

            unsat_l, unsat_h = select_scope("paired_unsaturated", s_rows)
            ols_c, lf, hf = _ols_intersection(unsat_l, unsat_h)
            unsat_ipis = len(unsat_l) // max(1, len(seeds_present))
            in_range = ols_c is not None and s_low <= ols_c <= s_high

            l_all = [r for r in s_rows if r["policy"] == LCM]
            h_all = [r for r in s_rows if r["policy"] == HCM]
            size_rows.append({
                "config_variant": variant_key,
                "arrival_mode": arr_mode,
                "ack_rate_mbps": ack_rate,
                "ampdu_max_mpdus": max_mpdus,
                "packet_bytes": pkt_bytes,
                "n_intervals": len(ipis),
                "unsaturated_intervals": unsat_ipis,
                "min_goodput_mbps": round(s_low, 4),
                "lcm_max_goodput_mbps": round(max(x for x, _ in lcm_curve), 4),
                "hcm_max_goodput_mbps": round(max(x for x, _ in hcm_curve), 4),
                "lcm_mean_ampdu": round(mean(x["dl_mean_mpdus_per_ppdu"] for x in l_all), 3),
                "hcm_mean_ampdu": round(mean(x["dl_mean_mpdus_per_ppdu"] for x in h_all), 3),
                "lcm_mean_rx_pct": round(mean(x["rx_pct"] for x in l_all), 3),
                "hcm_mean_rx_pct": round(mean(x["rx_pct"] for x in h_all), 3),
                "interp_crossover_mbps": round(interp_c, 4) if interp_c is not None else "",
                "ols_crossover_mbps": round(ols_c, 4) if ols_c is not None else "",
                "within_observed_range": in_range,
                "lcm_intercept_w": round(lf[0], 6) if lf else "",
                "lcm_slope_w_per_mbps": round(lf[1], 6) if lf else "",
                "hcm_intercept_w": round(hf[0], 6) if hf else "",
                "hcm_slope_w_per_mbps": round(hf[1], 6) if hf else "",
            })

    return seed_table, fit_rows, size_rows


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
            final_ret_ok = all(retains_service(s, b) for s, b in zip(subj_list, base_list))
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


def summarize_joint_ac_tcont(ac_seed_rows: list[dict]) -> list[dict]:
    """按 (scenario, policy, direction, ac) 汇总联合场景四类业务与光侧 T-CONT 1–4 端到端时延拆解。"""
    grouped: dict[tuple[str, str, str, str], list[dict]] = defaultdict(list)
    order: list[tuple[str, str, str, str]] = []
    for r in ac_seed_rows:
        key = (r["scenario"], r["policy"], r["direction"], r["ac"])
        if key not in grouped:
            order.append(key)
        grouped[key].append(r)

    out: list[dict] = []
    for key in order:
        items = sorted(grouped[key], key=lambda x: x["seed"])
        s0 = items[0]
        e2e_m, e2e_ci = mean_ci95([x["mean_e2e_delay_ms"] for x in items])
        p95_m, p95_ci = mean_ci95([x["p95_e2e_delay_ms"] for x in items])
        wifi_m, wifi_ci = mean_ci95([x["mean_wireless_delay_ms"] for x in items])
        opt_m, opt_ci = mean_ci95([x["mean_optical_delay_ms"] for x in items])
        out.append({
            "suite": s0["suite"],
            "scenario": s0["scenario"],
            "policy": s0["policy"],
            "power_profile": s0["power_profile"],
            "rf": s0["rf"],
            "sfus": s0["sfus"],
            "configured_load_per_ap_mbps": s0["configured_load_per_ap_mbps"],
            "direction": s0["direction"],
            "ac": s0["ac"],
            "tcont_type": s0["tcont_type"],
            "n_seeds": len(items),
            "delivered_packets_mean": round(mean(x["delivered_packets"] for x in items), 3),
            "delivery_pct_mean": round(mean(x["delivery_pct"] for x in items), 4),
            "mean_e2e_delay_ms_mean": round(e2e_m, 6),
            "mean_e2e_delay_ms_ci95": round(e2e_ci, 6),
            "p95_e2e_delay_ms_mean": round(p95_m, 6),
            "p95_e2e_delay_ms_ci95": round(p95_ci, 6),
            "p99_e2e_delay_ms_mean": round(mean(x["p99_e2e_delay_ms"] for x in items), 6),
            "mean_wireless_delay_ms_mean": round(wifi_m, 6),
            "mean_wireless_delay_ms_ci95": round(wifi_ci, 6),
            "mean_optical_delay_ms_mean": round(opt_m, 6),
            "mean_optical_delay_ms_ci95": round(opt_ci, 6),
        })
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--suite",
        choices=("all", "01-crossover", "02-interference", "03-ablation", "04-joint", "05-paper-crossover"),
        default="all",
    )
    parser.add_argument("--phase", choices=("pilot", "formal"), default="formal")
    parser.add_argument("--jar", type=Path, default=JAR)
    parser.add_argument("--work", type=Path, default=WORK_DIR)
    parser.add_argument("--output", type=Path, help="New experiment directory for final tables")
    parser.add_argument("--workers", type=int, default=min(12, os.cpu_count() or 4))
    parser.add_argument("--batch-size", type=int, default=20)
    args = parser.parse_args()


    root = args.work if args.phase == "pilot" else ROOT / "results"
    try:
        experiment = create_experiment_directory(root, args.output)
    except FileExistsError:
        parser.error(f"Choose a new experiment directory: {args.output}")
    output = experiment / "csv"
    output.mkdir()
    t0 = monotonic()
    args.work.mkdir(parents=True, exist_ok=True)

    if args.suite == "05-paper-crossover":
        seeds = FORMAL_SEEDS[:1] if args.phase == "pilot" else FORMAL_SEEDS[:3]
    else:
        seeds = FORMAL_SEEDS[:2] if args.phase == "pilot" else FORMAL_SEEDS
    scenarios = build_scenarios(args.suite)
    groups = [[(scen, seed, pol) for pol in scen.policies] for scen in scenarios for seed in seeds]
    jobs = [job for group in groups for job in group]

    command = compile_trace_runner(args.jar, args.work)
    packed: list[list[tuple[Scenario, int, str]]] = []
    for group in groups:
        if packed and len(packed[-1]) + len(group) <= args.batch_size:
            packed[-1].extend(group)
        else:
            packed.append(list(group))
    batches = [(group, command, args.work) for group in packed]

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
        s1_rows = [r for r in all_rows if r["suite"] == "01-crossover"]
        s1_seeds, s1_crossings = build_suite1_crossover(s1_rows)
        write_csv(output / "suite1-crossover-seeds.csv", tuple(s1_seeds[0].keys()), s1_seeds)
        write_csv(output / "suite1-crossings.csv", CROSSING_COLUMNS, s1_crossings)
        print("Suite 1 static crossovers:", flush=True)
        for c in s1_crossings:
            print(f"  {c['rf']:14s}: crossover={c['crossover_mbps']} Mb/s "
                  f"(CI95=[{c['bootstrap_ci95_low']}, {c['bootstrap_ci95_high']}], shift={c['crossover_shift_mbps']})", flush=True)

    # 提取并弹出联合场景逐类 AC / T-CONT 1–4 细粒度时延数据（保持 SEED_COLUMNS 原样不变）
    joint_ac_seed_rows: list[dict] = []
    for r in all_rows:
        extra = r.pop("_joint_ac_rows", None)
        if extra:
            joint_ac_seed_rows.extend(extra)

    # 实验二～四在线策略与消融数据汇总
    online_rows = [r for r in all_rows if r["suite"] in ("02-interference", "03-ablation", "04-joint")]
    if online_rows:
        summaries, paired = summarize_and_pair(online_rows)
        write_csv(output / "ca-sdps-seeds.csv", SEED_COLUMNS, online_rows)
        write_csv(output / "ca-sdps-summary.csv", SUMMARY_COLUMNS, summaries)
        write_csv(output / "ca-sdps-paired.csv", PAIRED_COLUMNS, paired)
    if joint_ac_seed_rows:
        joint_ac_summary = summarize_joint_ac_tcont(joint_ac_seed_rows)
        write_csv(output / "joint-ac-tcont-seeds.csv", JOINT_AC_SEED_COLUMNS, joint_ac_seed_rows)
        write_csv(output / "joint-ac-tcont-summary.csv", JOINT_AC_SUMMARY_COLUMNS, joint_ac_summary)

    # 实验五（论文 Fig. 2a 静态交叉复现与敏感性归因）
    if args.suite == "05-paper-crossover":
        e5_audit_rows = [r for r in all_rows if r["suite"] == "05-paper-e5-audit"]
        paper_rows = [r for r in all_rows if r["suite"] == "05-paper-crossover"]
        p_seeds, p_fits, p_sizes = build_suite5_paper_crossover(e5_audit_rows, paper_rows)
        write_csv(output / "paper-crossover-seeds.csv", PAPER_SEED_COLUMNS, p_seeds)
        write_csv(output / "paper-crossover-fits.csv", PAPER_FIT_COLUMNS, p_fits)
        write_csv(output / "paper-crossover-by-size.csv", PAPER_SIZE_COLUMNS, p_sizes)
        print("Suite 5 paper-style static crossover fits:", flush=True)
        for f_row in p_fits:
            print(
                f"  {f_row['config_variant']:18s} [{f_row['fit_scope']:18s}]: "
                f"crossover={f_row['crossover_mbps']} Mb/s "
                f"(CI95=[{f_row['bootstrap_ci95_low']}, {f_row['bootstrap_ci95_high']}])",
                flush=True,
            )

    manifest = {
        "suite": args.suite,
        "phase": args.phase,
        "seeds": list(seeds),
        "energy_endpoint": "max MAC-settled business time across policies for each scenario/seed, including idle alignment",
        "traffic_end_us": "scenario.window_us; interference, feedback, scans and control continue through drain_limit_us",
        "valid_saving_delivery_unit": "final delivered bits and fixed-window goodput, each at least 99% of baseline",
        "total_java_runs": len(jobs),
        "wall_seconds": round(monotonic() - t0, 2),
        "jar_sha256": sha256(args.jar.read_bytes()).hexdigest(),
    }
    (output / "experiment-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Done: {len(jobs)} runs verified and exported to {experiment} in {monotonic() - t0:.1f}s.", flush=True)


if __name__ == "__main__":
    main()
