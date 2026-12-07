from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from carpool_ab_arbiter.carpool_exp_registry import CarpoolExpRegistryService
from carpool_ab_arbiter.core import BucketBoundaryError
from carpool_ab_arbiter.noshow_guard_breaker.contracts import TrippedArmState
from carpool_ab_arbiter.ride_layer_router import RideLayerRouterService
from carpool_ab_arbiter.seat_bucket_assigner import SeatBucketAssignerService
from carpool_ab_arbiter.seat_bucket_assigner.salted_hasher import compute_salted_bps, match_arm_half_open


class TestSeatBucketAssigner(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.registry = CarpoolExpRegistryService(Path(self._tmp.name) / "assign.db")
        self.snap = self.registry.ensure_initialized()
        self.router = RideLayerRouterService()
        self.assigner = SeatBucketAssignerService()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_deterministic_salted_hash_stability(self) -> None:
        s1 = compute_salted_bps("salt_seat_pricing_2026", "pax_10086", "BJ-TJ")
        s2 = compute_salted_bps("salt_seat_pricing_2026", "pax_10086", "BJ-TJ")
        self.assertEqual(s1, s2)
        self.assertTrue(0 <= s1 < 10000)

    def test_orthogonal_layers_produce_independent_buckets(self) -> None:
        s_a = compute_salted_bps("salt_seat_pricing_2026", "pax_10086", "BJ-TJ")
        s_b = compute_salted_bps("salt_detour_match_2026", "pax_10086", "BJ-TJ")
        self.assertNotEqual(s_a, s_b)

    def test_half_open_boundary_slots_matched_exact(self) -> None:
        ly = self.snap.layers[0]
        self.assertEqual(match_arm_half_open(ly.arms, 0).arm_id, "control_base")
        self.assertEqual(match_arm_half_open(ly.arms, 4999).arm_id, "control_base")
        self.assertEqual(match_arm_half_open(ly.arms, 5000).arm_id, "treat_dynamic_split")
        self.assertEqual(match_arm_half_open(ly.arms, 9999).arm_id, "treat_early_bird")
        with self.assertRaises(BucketBoundaryError):
            match_arm_half_open(ly.arms, 10000)

    def test_tripped_arm_forces_baseline_for_hashed_passenger(self) -> None:
        ly = self.snap.layers[0]
        target_pax = next(
            f"pax_test_{i}"
            for i in range(100)
            if match_arm_half_open(ly.arms, compute_salted_bps(ly.salt, f"pax_test_{i}", "BJ-TJ")).arm_id == "treat_dynamic_split"
        )
        trip = TrippedArmState("layer_seat_pricing::treat_dynamic_split", "layer_seat_pricing", "treat_dynamic_split", True, 0.25, 100, "spike", "h", 1)
        plan = self.router.build_route_plan("r_t", self.snap, [], [trip])
        dec = self.assigner.assign_ride("r_t", target_pax, "BJ-TJ", self.snap, plan)
        self.assertEqual(dec.assignments[0].selected_arm, "control_base")
        self.assertTrue(dec.assignments[0].was_tripped_fallback)

    def test_cache_hit_and_invalidation_on_config_hash(self) -> None:
        plan = self.router.build_route_plan("r1", self.snap, [], [])
        d1 = self.assigner.assign_ride("r1", "pax_1", "BJ-TJ", self.snap, plan)
        d2 = self.assigner.assign_ride("r2", "pax_1", "BJ-TJ", self.snap, plan)
        self.assertFalse(d1.served_from_cache)
        self.assertTrue(d2.served_from_cache)
        ep0 = self.assigner.cache_epoch
        self.assertTrue(self.assigner.invalidate_on_config_hash("changed_hash"))
        self.assertGreater(self.assigner.cache_epoch, ep0)

    def test_preview_distribution_covers_all_1000_passengers(self) -> None:
        pax_list = [f"pax_{i}" for i in range(1000)]
        counts = self.assigner.preview_bucket_distribution("layer_seat_pricing", self.snap, pax_list)
        self.assertEqual(sum(counts.values()), 1000)
        self.assertTrue(all(v > 0 for v in counts.values()))


if __name__ == "__main__":
    unittest.main()
