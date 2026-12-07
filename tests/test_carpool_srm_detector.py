from __future__ import annotations

import decimal
import math
import tempfile
import unittest
from pathlib import Path

from carpool_ab_arbiter.carpool_exp_registry import CarpoolExpRegistryService
from carpool_ab_arbiter.carpool_srm_detector import CarpoolSrmDetectorService


class TestCarpoolSrmDetector(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.registry = CarpoolExpRegistryService(Path(self._tmp.name) / "srm.db")
        self.registry.ensure_initialized()
        self.layer = self.registry.get_layer("layer_seat_pricing")
        self.detector = CarpoolSrmDetectorService(chi2_critical=10.8276)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_extreme_logits_softmax_matches_decimal_parity(self) -> None:
        """+-500 logits never overflow math.exp and match 60-digit Decimal within 1e-6."""
        logits = [-500.0, 498.5, 500.0, -499.0]
        probs = self.detector.normalize_arm_logits(logits)
        self.assertTrue(all(math.isfinite(p) for p in probs))
        self.assertAlmostEqual(sum(probs), 1.0, places=9)

        ctx = decimal.Context(prec=60)
        with decimal.localcontext(ctx):
            d_exps = [decimal.Decimal(str(x)).exp() for x in logits]
            d_sum = sum(d_exps)
            d_probs = [float(e / d_sum) for e in d_exps]

        for got, ref in zip(probs, d_probs):
            self.assertLess(abs(got - ref), 1e-6)

    def test_balanced_traffic_passes_without_srm(self) -> None:
        counts = {"control_base": 5010, "treat_dynamic_split": 2995, "treat_early_bird": 1995}
        rep = self.detector.check_srm(self.layer, counts)
        self.assertFalse(rep.srm_detected)
        self.assertEqual(rep.status, "BALANCED")
        self.assertLess(rep.chi2_statistic, 10.8276)

    def test_skewed_traffic_triggers_srm_alert(self) -> None:
        counts = {"control_base": 6200, "treat_dynamic_split": 2400, "treat_early_bird": 1400}
        rep = self.detector.check_srm(self.layer, counts)
        self.assertTrue(rep.srm_detected)
        self.assertEqual(rep.status, "SRM_ALERT")
        self.assertGreater(rep.chi2_statistic, 10.8276)
        self.assertGreater(rep.g_test_statistic, 10.8276)

    def test_zero_total_exposure_guarded_without_zerodivision(self) -> None:
        rep = self.detector.check_srm(self.layer, {})
        self.assertTrue(rep.zero_div_guarded)
        self.assertEqual(rep.status, "ZERO_EXPOSURE_WINDOW")
        self.assertEqual(rep.chi2_statistic, 0.0)

    def test_single_zero_arm_flagged_in_zero_exposure_arms(self) -> None:
        counts = {"control_base": 5000, "treat_dynamic_split": 3000, "treat_early_bird": 0}
        rep = self.detector.check_srm(self.layer, counts)
        self.assertIn("treat_early_bird", rep.zero_exposure_arms)
        self.assertTrue(rep.srm_detected)

    def test_log_partition_stable_at_plus_500(self) -> None:
        val = self.detector.log_partition([500.0, 500.0])
        self.assertAlmostEqual(val, 500.0 + math.log(2.0), places=6)


if __name__ == "__main__":
    unittest.main()
