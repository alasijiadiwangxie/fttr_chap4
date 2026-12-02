"""Regression checks for CA-SDPS experiment accounting."""

import unittest

from ca_sdps_run import _find_crossover, retains_service


class CaSdpsRunTest(unittest.TestCase):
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
