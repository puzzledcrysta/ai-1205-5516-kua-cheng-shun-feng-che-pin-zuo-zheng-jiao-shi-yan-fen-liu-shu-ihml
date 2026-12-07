from __future__ import annotations

import math
import unittest

from carpool_ab_arbiter.fare_cuped_estimator import FareCupedEstimatorService
from carpool_ab_arbiter.fare_cuped_estimator.cuped_math import welford_bivariate_stats


class TestFareCupedEstimator(unittest.TestCase):
    def setUp(self) -> None:
        self.estimator = FareCupedEstimatorService(cuped_eps=1e-9)
        self.assign_ts = 1733371200

    def test_welford_1e5_offset_and_constant_covariate(self) -> None:
        """1e5 fare offsets avoid negative variance and constant covariates yield theta=0."""
        xs = [100000.0 + 10.0, 100000.0 + 20.0, 100000.0 + 30.0]
        ys = [100000.0 + 15.0, 100000.0 + 25.0, 100000.0 + 35.0]
        mx, my, vx, vy, cov = welford_bivariate_stats(xs, ys)
        self.assertAlmostEqual(mx, 100020.0, places=6)
        self.assertAlmostEqual(my, 100025.0, places=6)
        self.assertGreater(vx, 0.0)
        self.assertAlmostEqual(cov / vx, 1.0, places=5)

        const_obs = [
            {"arm_id": "ctrl", "post_fare_cents": 100010.0, "pre_fare_cents": 100000.0, "covariate_ts": self.assign_ts - 100},
            {"arm_id": "ctrl", "post_fare_cents": 100020.0, "pre_fare_cents": 100000.0, "covariate_ts": self.assign_ts - 50},
            {"arm_id": "trt", "post_fare_cents": 100030.0, "pre_fare_cents": 100000.0, "covariate_ts": self.assign_ts - 100},
            {"arm_id": "trt", "post_fare_cents": 100040.0, "pre_fare_cents": 100000.0, "covariate_ts": self.assign_ts - 50},
        ]
        rep = self.estimator.estimate_lift(const_obs, "ctrl", "trt", self.assign_ts)
        self.assertEqual(rep.theta, 0.0)
        self.assertTrue(rep.zero_div_guarded)
        self.assertAlmostEqual(rep.cuped_lift, 20.0, places=5)

    def test_rejects_post_assignment_covariate_leakage(self) -> None:
        """covariates with covariate_ts >= assign_ts are strictly excluded from CUPED."""
        obs = [
            {"arm_id": "ctrl", "post_fare_cents": 3000.0, "pre_fare_cents": 2900.0, "covariate_ts": self.assign_ts - 300},
            {"arm_id": "ctrl", "post_fare_cents": 3200.0, "pre_fare_cents": 3100.0, "covariate_ts": self.assign_ts - 200},
            {"arm_id": "ctrl", "post_fare_cents": 9000.0, "pre_fare_cents": 9000.0, "covariate_ts": self.assign_ts},
            {"arm_id": "trt", "post_fare_cents": 3400.0, "pre_fare_cents": 2950.0, "covariate_ts": self.assign_ts - 300},
            {"arm_id": "trt", "post_fare_cents": 3600.0, "pre_fare_cents": 3150.0, "covariate_ts": self.assign_ts - 100},
            {"arm_id": "trt", "post_fare_cents": 8000.0, "pre_fare_cents": 8000.0, "covariate_ts": self.assign_ts + 50},
        ]
        rep = self.estimator.estimate_lift(obs, "ctrl", "trt", self.assign_ts)
        self.assertEqual(rep.leakage_rejected_count, 2)
        self.assertEqual(rep.arms[0].sample_count, 2)
        self.assertEqual(rep.arms[1].sample_count, 2)

    def test_zero_exposure_arm_guarded(self) -> None:
        """zero observations in control or treatment arm returns ZERO_EXPOSURE_ARM without ZeroDivisionError."""
        only_ctrl = [
            {"arm_id": "ctrl", "post_fare_cents": 3000.0, "pre_fare_cents": 2900.0, "covariate_ts": self.assign_ts - 100},
        ]
        rep = self.estimator.estimate_lift(only_ctrl, "ctrl", "trt", self.assign_ts)
        self.assertTrue(rep.zero_div_guarded)
        self.assertEqual(rep.status, "ZERO_EXPOSURE_ARM")
        self.assertEqual(rep.cuped_lift, 0.0)

    def test_cuped_reduces_variance_for_correlated_fares(self) -> None:
        obs = [
            {"arm_id": "ctrl", "post_fare_cents": 2000.0, "pre_fare_cents": 1950.0, "covariate_ts": self.assign_ts - 400},
            {"arm_id": "ctrl", "post_fare_cents": 4000.0, "pre_fare_cents": 3950.0, "covariate_ts": self.assign_ts - 300},
            {"arm_id": "ctrl", "post_fare_cents": 6000.0, "pre_fare_cents": 5950.0, "covariate_ts": self.assign_ts - 200},
            {"arm_id": "trt", "post_fare_cents": 2200.0, "pre_fare_cents": 1950.0, "covariate_ts": self.assign_ts - 400},
            {"arm_id": "trt", "post_fare_cents": 4200.0, "pre_fare_cents": 3950.0, "covariate_ts": self.assign_ts - 300},
            {"arm_id": "trt", "post_fare_cents": 6200.0, "pre_fare_cents": 5950.0, "covariate_ts": self.assign_ts - 200},
        ]
        rep = self.estimator.estimate_lift(obs, "ctrl", "trt", self.assign_ts)
        self.assertGreater(rep.theta, 0.9)
        self.assertGreater(rep.arms[0].variance_reduction_pct, 90.0)
        self.assertAlmostEqual(rep.cuped_lift, 200.0, places=2)

    def test_evaluate_multiple_treatment_arms_and_telemetry(self) -> None:
        obs = [
            {"arm_id": "ctrl", "post_fare_cents": 3000.0, "pre_fare_cents": 2900.0, "covariate_ts": self.assign_ts - 100},
            {"arm_id": "ctrl", "post_fare_cents": 3200.0, "pre_fare_cents": 3100.0, "covariate_ts": self.assign_ts - 50},
            {"arm_id": "t1", "post_fare_cents": 3300.0, "pre_fare_cents": 3000.0, "covariate_ts": self.assign_ts - 100},
            {"arm_id": "t1", "post_fare_cents": 3500.0, "pre_fare_cents": 3200.0, "covariate_ts": self.assign_ts - 50},
            {"arm_id": "t2", "post_fare_cents": 3100.0, "pre_fare_cents": 3000.0, "covariate_ts": self.assign_ts - 100},
        ]
        reports = self.estimator.evaluate_treatment_arms(obs, "ctrl", ["t1", "t2"], self.assign_ts)
        self.assertEqual(len(reports), 2)
        telem = self.estimator.summary_telemetry()
        self.assertEqual(telem["evaluations_run"], 2)

    def test_nan_covariate_filtered_out_safely(self) -> None:
        obs = [
            {"arm_id": "ctrl", "post_fare_cents": 3000.0, "pre_fare_cents": float("nan"), "covariate_ts": self.assign_ts - 100},
            {"arm_id": "ctrl", "post_fare_cents": 3100.0, "pre_fare_cents": 3000.0, "covariate_ts": self.assign_ts - 50},
            {"arm_id": "trt", "post_fare_cents": 3300.0, "pre_fare_cents": 3100.0, "covariate_ts": self.assign_ts - 50},
        ]
        rep = self.estimator.estimate_lift(obs, "ctrl", "trt", self.assign_ts)
        self.assertEqual(rep.leakage_rejected_count, 1)
        self.assertTrue(math.isfinite(rep.cuped_lift))


if __name__ == "__main__":
    unittest.main()
