"""Regression checks for CA-SDPS experiment accounting."""

import unittest

from ca_sdps_design import PAPER_INTERVAL_US, PAPER_PACKET_BYTES, build_scenarios
from ca_sdps_run import _find_crossover, build_suite1_crossover, retains_service


class CaSdpsRunTest(unittest.TestCase):
    def test_interference_grid_uses_same_poisson_cells_as_paper_reference(self):
        scenarios = build_scenarios("01-crossover")
        self.assertEqual(5 * len(PAPER_PACKET_BYTES) * len(PAPER_INTERVAL_US), len(scenarios))
        for scenario in scenarios:
            self.assertEqual("poisson", scenario.arrival_mode)
            self.assertEqual(24, scenario.ack_rate_mbps)
            self.assertEqual(8, scenario.ampdu_max_mpdus)
        self.assertEqual(
            {(s.packet_bytes, s.interval_us) for s in scenarios if s.rf == "clear"},
            {(size, interval) for size in PAPER_PACKET_BYTES for interval in PAPER_INTERVAL_US},
        )

    def test_pooled_crossover_uses_goodput_without_integer_load_collisions(self):
        rows = []
        for size in PAPER_PACKET_BYTES:
            for interval in PAPER_INTERVAL_US:
                goodput = size * 8 / interval
                for policy, intercept, slope in (("always-lcm", 7.0, 0.06), ("always-hcm", 8.0, 0.02)):
                    rows.append({
                        "rf": "clear", "packet_bytes": size, "interval_us": interval,
                        "configured_load_per_ap_mbps": goodput, "seed": 223019, "policy": policy,
                        "power_w_per_ap": intercept + slope * goodput,
                        "complete_energy_j": 0.0, "goodput_mbps": goodput,
                        "mean_delay_ms": 1.0, "dl_mean_mpdus_per_ppdu": 1.0,
                        "final_success_pct": 100.0,
                        "input_sha256": f"{size}-{interval}", "rf_sha256": "clear",
                    })
        seeds, crossings = build_suite1_crossover(rows)
        self.assertEqual(128, len(seeds))
        self.assertAlmostEqual(25.0, crossings[0]["crossover_mbps"], places=4)
        self.assertTrue(crossings[0]["supported_in_common_range"])

    def test_crossover_at_final_observed_point(self):
        crossing, *_ = _find_crossover([(0, 0), (1, 1)], [(0, 1), (1, 1)])
        self.assertEqual(1, crossing)

    def test_large_packet_loss_fails_bit_retention(self):
        # 100 packets: 90 x 500 B and 10 x 1500 B. Losing one large
        # packet retains 99% by count but only 97.5% by bits.
        baseline = {"delivered_final_bits": 480_000, "goodput_mbps": 10.0}
        subject = {"delivered_final_bits": 468_000, "goodput_mbps": 10.0}
        self.assertFalse(retains_service(subject, baseline))


if __name__ == "__main__":
    unittest.main()
