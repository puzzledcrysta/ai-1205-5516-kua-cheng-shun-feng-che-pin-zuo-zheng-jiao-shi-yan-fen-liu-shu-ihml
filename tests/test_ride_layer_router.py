from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from carpool_ab_arbiter.carpool_exp_registry import CarpoolExpRegistryService
from carpool_ab_arbiter.noshow_guard_breaker.contracts import TrippedArmState
from carpool_ab_arbiter.ride_layer_router import RideLayerRouterService


class TestRideLayerRouter(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.registry = CarpoolExpRegistryService(Path(self._tmp.name) / "rt.db")
        self.snap = self.registry.ensure_initialized()
        self.router = RideLayerRouterService()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_override_precedence_order_invariant(self) -> None:
        """permuting override rule order yields identical winning arm and rule_id."""
        ov_a = [
            {"rule_id": "r_corridor", "scope": "corridor", "layer_id": "layer_seat_pricing", "target_arm": "treat_dynamic_split"},
            {"rule_id": "r_pax", "scope": "passenger", "layer_id": "layer_seat_pricing", "target_arm": "control_base"},
        ]
        ov_b = list(reversed(ov_a))
        plan_a = self.router.build_route_plan("req_1", self.snap, ov_a, [])
        plan_b = self.router.build_route_plan("req_2", self.snap, ov_b, [])
        self.assertEqual(plan_a.directives[0].forced_arm, "control_base")
        self.assertEqual(plan_a.directives[0].winning_rule_id, "r_pax")
        self.assertEqual(plan_a.directives[0].forced_arm, plan_b.directives[0].forced_arm)
        self.assertEqual(plan_a.directives[0].winning_rule_id, plan_b.directives[0].winning_rule_id)

    def test_breaker_trip_overrides_passenger_pin(self) -> None:
        """tripped breaker outranks passenger override and forces baseline."""
        trip = TrippedArmState(
            trip_key="layer_seat_pricing::treat_dynamic_split",
            layer_id="layer_seat_pricing",
            arm_id="treat_dynamic_split",
            tripped=True,
            noshow_rate=0.24,
            sample_count=100,
            reason="spike",
            config_hash="h1",
            tripped_ms=1000,
        )
        ov = [{"rule_id": "r_pax", "scope": "passenger", "layer_id": "layer_seat_pricing", "target_arm": "treat_dynamic_split"}]
        plan = self.router.build_route_plan("req_brk", self.snap, ov, [trip])
        self.assertEqual(plan.directives[0].forced_arm, "control_base")
        self.assertTrue(plan.directives[0].winning_rule_id.startswith("breaker_block:"))

    def test_config_hash_change_invalidates_router_cache(self) -> None:
        """global_config_hash change flushes compiled route cache and increments cache_epoch."""
        p1 = self.router.build_route_plan("req_c", self.snap, [], [])
        ep1 = self.router.cache_epoch
        new_snap = self.registry.publish_layer(
            {
                "layer_id": "layer_seat_pricing",
                "layer_order": 1,
                "salt": "salt_seat_pricing_2026_new",
                "arms": [
                    {"arm_id": "control_base", "low_bps": 0, "high_bps": 5000, "is_baseline": True},
                    {"arm_id": "treat_dynamic_split", "low_bps": 5000, "high_bps": 10000, "is_baseline": False},
                ],
            },
            expected_revision=1,
        )
        p2 = self.router.build_route_plan("req_c", new_snap, [], [])
        self.assertGreater(self.router.cache_epoch, ep1)
        self.assertNotEqual(p2.global_config_hash, p1.global_config_hash)

    def test_unknown_override_arm_ignored_cleanly(self) -> None:
        ov = [{"rule_id": "bad", "scope": "passenger", "layer_id": "layer_seat_pricing", "target_arm": "nonexistent"}]
        plan = self.router.build_route_plan("req_unk", self.snap, ov, [])
        self.assertIsNone(plan.directives[0].forced_arm)
        self.assertEqual(plan.directives[0].winning_rule_id, "HASH_BUCKET_DEFAULT")

    def test_orthogonal_layers_sorted_by_layer_order(self) -> None:
        plan = self.router.build_route_plan("req_ord", self.snap, [], [])
        self.assertEqual([d.layer_id for d in plan.directives], ["layer_seat_pricing", "layer_detour_match"])

    def test_salt_orthogonality_check_passes(self) -> None:
        res = self.router.check_orthogonality(self.snap)
        self.assertTrue(res["orthogonal"])
        self.assertEqual(res["collisions"], [])


if __name__ == "__main__":
    unittest.main()
