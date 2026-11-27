"""Directed tests for E5 power integration, causal RF replay and crossing inference."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from e5_design import B3, DEVELOPMENT_SEEDS, E3, FIXED, FORMAL_SEEDS, HCM, HYST, LCM, PAPER
from e5_design import RfStage, Scenario, continued, cross_case, duty_case, formal, intensity_case, interference, packet_fixture
from e5_design import policy_overrides, power_settings, scenario_settings, sensitivity, static_radio, training
from e5_run import WORK, compile_runner, observed_prefix, run_batch
from e5_stats import intersections, linear_sinr
from pon_experiment_io import ROOT
from verify_c1_ap_observation import time_ns, write_properties
from verify_c2b1_sinr_per import parse_trace
from verify_c_phase import events


class E5DesignTest(TestCase):
    def test_formal_grid_and_seed_separation(self):
        jobs = tuple(formal())
        self.assertEqual(4540, len(FORMAL_SEEDS) * sum(len(e.policies) for e in jobs))
        self.assertEqual(153, len(DEVELOPMENT_SEEDS) * sum(len(e.policies) for e in training()))
        self.assertFalse(set(FORMAL_SEEDS) & set(DEVELOPMENT_SEEDS))
        self.assertEqual(len(jobs), len({e.case.name for e in jobs}))
        self.assertEqual({e.case.window_us for e in jobs}, {500_000})

    def test_seeded_signal_and_input_pairing(self):
        seed = FORMAL_SEEDS[0]
        case = duty_case("secondary", 45, 20)
        weak = intensity_case("secondary", "weak")
        mid = intensity_case("secondary", "medium")
        replay = continued(case)
        self.assertEqual(case, intensity_case("secondary", "strong"))
        self.assertEqual(packet_fixture(case, seed), packet_fixture(replay, seed))
        self.assertEqual(packet_fixture(weak, seed), packet_fixture(mid, seed))
        pulse_times = lambda exp: [pulse[:4] for pulse in interference(exp, seed)]
        self.assertEqual(pulse_times(case), pulse_times(mid))
        self.assertEqual(pulse_times(case), pulse_times(weak))
        cut = case.case.window_us
        prefix = [(sfu, sub, start, min(end, cut), ap, sta) for sfu, sub, start, end, ap, sta in interference(replay, seed)
                  if start < cut]
        self.assertEqual(prefix, list(interference(case, seed)))
        self.assertTrue(any(row[2] >= cut for row in interference(replay, seed)))
        self.assertAlmostEqual(18.6680, linear_sinr(-84), 4)

    def test_same_experiment_power_is_the_only_non_policy_sensitivity_change(self):
        case = duty_case("primary", 75, 35)
        seed = FORMAL_SEEDS[0]
        fixture = packet_fixture(case, seed)
        main = scenario_settings(case, seed, fixture)
        b3 = scenario_settings(sensitivity(case), seed, fixture)
        self.assertEqual(dict(power_settings(PAPER)), {k: main[k] for k, _ in power_settings(PAPER)})
        self.assertEqual({k for k in main if main[k] != b3[k]}, {k for k, _ in power_settings(PAPER)})
        tuning = dict(fixed=31, lower=21, upper=33)
        for policy in (LCM, HCM, FIXED, HYST):
            self.assertNotIn("wifi.channel.scan.schedule", policy_overrides(case, policy, tuning))
        self.assertIn("wifi.channel.scan.schedule", policy_overrides(case, E3, tuning))

    def test_only_crosses_at_interpolated_shared_goodput(self):
        points = [dict(comparable=True, lcm_goodput=10, hcm_goodput=11, lcm_power=7, hcm_power=7.5),
                  dict(comparable=True, lcm_goodput=20, hcm_goodput=21, lcm_power=9, hcm_power=7.5)]
        support, roots = intersections(points)
        self.assertEqual([12.5], roots)
        self.assertEqual((11, 20), (support[0][0], support[-1][0]))
        points[1]["comparable"] = False
        self.assertEqual(([], []), intersections(points))


class E5JavaTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner, cls.version = compile_runner(detail=True)

    def run_case(self, cfg):
        with TemporaryDirectory(dir=WORK) as temp:
            paths = Path(temp) / "e5.properties", Path(temp) / "e5.log"
            write_properties(paths[0], cfg)
            subprocess.run([*self.runner, *map(str, paths)], cwd=ROOT, check=True, capture_output=True, timeout=100)
            return parse_trace(paths[1].read_text(encoding="utf-8"))

    def test_real_power_model_preserves_switch_charge_and_recalculates_idle_payback(self):
        cases = ((B3, False, 767_573, 184.2175, 7.62, 7.38), (B3, True, 1_535_146, 184.2175, 7.62, 7.38),
                 (PAPER, False, 171_464, 164.605, 7.92, 6.96), (PAPER, True, 195_959, 164.605, 7.92, 6.96))
        for profile, scan, payback_ns, premium, hcm, lcm in cases:
            case = Scenario(replace(cross_case("clear", 5).case, power=profile, per_ap_mbps=0, window_us=20_000))
            options = policy_overrides(case, E3, {})
            if not scan:
                options = {k: v for k, v in options.items() if not k.startswith("wifi.channel.scan.")}
            cfg = scenario_settings(case, 11, []) | options | {"sfu.1.wifi.ap.mode": "HCM"}
            rows = self.run_case(cfg)
            actual = events(rows, "WIFI_AP_D4_DECISION")[0]
            self.assertEqual(("HCM", "LCM"), (actual["current_mode"], actual["candidate_mode"]))
            self.assertEqual(payback_ns, int(actual["economic_residency_ns"]))
            self.assertAlmostEqual(premium, float(actual["round_trip_premium_uj"]), 9)
            self.assertAlmostEqual(hcm * 5000, float(actual["keep_uj"]), 7)
            scan_budget = .12 if scan else 0
            self.assertAlmostEqual(scan_budget, float(actual["scan_power_w"]), 9)
            self.assertAlmostEqual((lcm + scan_budget) * 4974.75 + 8.75 * 25.25, float(actual["change_uj"]), 7)
            switch = events(rows, "WIFI_AP_SWITCH_END")[0]
            self.assertEqual(("HCM", "LCM"), (switch["from_mode"], switch["to_mode"]))
            self.assertAlmostEqual(8.75 * 25.25, float(switch["switch_energy_uj"]), 7)
            energy = next(row for row in rows if row.get("summary") == "WIFI_AP_ENERGY")
            total = hcm * 5000 + 8.75 * 25.25 + lcm * (20_000 - 5025.25)
            self.assertAlmostEqual(total, float(energy["total_energy_uj"]), 7)

    def test_real_prediction_prices_active_and_unserved_work_with_the_paper_profile(self):
        case = replace(cross_case("primary", 100).case, window_us=40_000)
        exp = Scenario(case, rf_stages=static_radio(case))
        cfg = scenario_settings(exp, 13, packet_fixture(exp, 13)) | policy_overrides(exp, E3, {})
        rows = events(self.run_case(cfg), "WIFI_AP_ENERGY_MODE_DECISION")
        positive_tails = 0
        for row in rows:
            numbers = lambda *keys: (float(row[k]) for k in keys)
            watts = lambda mode, state: float(cfg[f"wifi.ap.energy.{mode.lower()}.{state}.w"])
            current, candidate = row["current_mode"], row["candidate_mode"]
            for state in ("tx", "rx"):
                spent, prefix, reported = numbers(f"{state}_ns", f"prefix_{state}_ns", f"{state}_uj")
                self.assertAlmostEqual((prefix * watts(current, state) + (spent - prefix) * watts(candidate, state)) / 1000,
                                       reported, 7)
            wait, cca, tx, rx, idle_ns, idle_uj = numbers("local_wait_ns", "cca_wait_ns", "prefix_tx_ns", "prefix_rx_ns", "idle_ns", "idle_uj")
            prefix = wait - tx - rx
            expected_idle = (prefix * watts(current, "idle") + cca * watts(row["projected_mode"], "idle")
                             + (idle_ns - cca - prefix) * watts(candidate, "idle")) / 1000
            self.assertAlmostEqual(expected_idle, idle_uj, 7)
            tail, duration, unserved, success, full_tx, full_rx = numbers("tail_uj", "tail_ns", "unserved_bits", "full_success_bits", "full_tx_ns", "full_rx_ns")
            if isfinite(tail) and tail > 0:
                scale = unserved / success
                tx, rx = full_tx * scale, full_rx * scale
                expected = (tx * watts(candidate, "tx") + rx * watts(candidate, "rx") + (duration - tx - rx) * watts(candidate, "idle")) / 1000
                self.assertAlmostEqual(expected, tail, 7)
                positive_tails += 1
        self.assertGreater(positive_tails, 0)

    def test_cut_and_continue_have_same_java_prefix_for_bidirectional_pon(self):
        joint = next(e for e in formal() if e.case.name == "joint-2sfu")
        case = replace(joint.case, window_us=25_000)
        experiment = replace(joint, case=case, rf_stages=(RfStage(0, case.window_us, "secondary", 35, "strong"),))
        fixture = packet_fixture(experiment, 17)
        rows = [self.run_case(scenario_settings(exp, 17, fixture) | policy_overrides(exp, E3, {}))
                for exp in (experiment, continued(experiment))]
        cutoff = case.window_us * 1000
        self.assertEqual(observed_prefix(rows[0], cutoff), observed_prefix(rows[1], cutoff))
        self.assertTrue(events(rows[0], "PON_DBA_DATA_START"))
        self.assertTrue(any(time_ns(r) > cutoff for r in events(rows[1], "WIFI_EXTERNAL_CCA")))

    def test_exports_actual_mode_intervals_for_every_joint_ap(self):
        base = next(e for e in formal() if e.case.name == "joint-2sfu")
        case = replace(base.case, window_us=25_000)
        trial = replace(base, case=case, policies=(E3,), rf_stages=())
        with TemporaryDirectory(dir=WORK) as directory:
            _, intervals = run_batch((trial, FORMAL_SEEDS[0], Path(directory).name, {}, self.runner, self.version))
        for sfu in ("1", "2"):
            segments = [r for r in intervals if r["sfu_id"] == sfu]
            self.assertEqual(0, segments[0]["start_ns"])
            self.assertEqual(case.window_us * 1000, segments[-1]["end_ns"])
            self.assertEqual([r["end_ns"] for r in segments[:-1]], [r["start_ns"] for r in segments[1:]])

