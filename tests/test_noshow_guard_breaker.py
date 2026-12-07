from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from carpool_ab_arbiter.carpool_exp_registry import CarpoolExpRegistryService
from carpool_ab_arbiter.noshow_guard_breaker import NoshowGuardBreakerService


class TestNoshowGuardBreaker(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "brk.db"
        self.registry = CarpoolExpRegistryService(self.db_path)
        self.registry.ensure_initialized()
        self.breaker = NoshowGuardBreakerService(
            db_path=self.db_path,
            registry=self.registry,
            noshow_threshold=0.12,
            min_samples=20,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_trips_treatment_arm_above_threshold_and_updates_hash(self) -> None:
        before_hash = self.registry.snapshot().global_config_hash
        out = self.breaker.evaluate_arm("layer_seat_pricing", "treat_dynamic_split", completed_rides=100, noshow_rides=25)
        self.assertTrue(out.state.tripped)
        self.assertEqual(out.action_taken, "TRIPPED_TO_CONTROL")
        self.assertEqual(out.fallback_target_arm, "control_base")
        self.assertNotEqual(out.new_global_config_hash, before_hash)

    def test_healthy_noshow_rate_keeps_arm_active(self) -> None:
        out = self.breaker.evaluate_arm("layer_seat_pricing", "treat_early_bird", completed_rides=100, noshow_rides=5)
        self.assertFalse(out.state.tripped)
        self.assertEqual(out.action_taken, "HEALTHY_CONTINUE")
        self.assertEqual(out.fallback_target_arm, "treat_early_bird")

    def test_insufficient_samples_holds_without_tripping(self) -> None:
        out = self.breaker.evaluate_arm("layer_seat_pricing", "treat_dynamic_split", completed_rides=5, noshow_rides=4)
        self.assertFalse(out.state.tripped)
        self.assertEqual(out.action_taken, "HOLD_INSUFFICIENT_SAMPLES")

    def test_zero_completed_rides_guarded(self) -> None:
        out = self.breaker.evaluate_arm("layer_seat_pricing", "treat_dynamic_split", completed_rides=0, noshow_rides=0)
        self.assertFalse(out.state.tripped)
        self.assertEqual(out.state.noshow_rate, 0.0)

    def test_baseline_arm_exempt_from_tripping(self) -> None:
        out = self.breaker.evaluate_arm("layer_seat_pricing", "control_base", completed_rides=100, noshow_rides=40)
        self.assertFalse(out.state.tripped)
        self.assertEqual(out.action_taken, "BASELINE_EXEMPT")

    def test_reset_arm_clears_tripped_state(self) -> None:
        self.breaker.evaluate_arm("layer_seat_pricing", "treat_dynamic_split", completed_rides=100, noshow_rides=30)
        self.assertEqual(len(self.breaker.active_trips()), 1)
        res = self.breaker.reset_arm("layer_seat_pricing", "treat_dynamic_split")
        self.assertFalse(res.state.tripped)
        self.assertEqual(len(self.breaker.active_trips()), 0)


if __name__ == "__main__":
    unittest.main()
