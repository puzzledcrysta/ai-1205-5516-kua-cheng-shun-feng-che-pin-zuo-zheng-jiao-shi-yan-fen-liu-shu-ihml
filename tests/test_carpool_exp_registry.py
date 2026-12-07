from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from carpool_ab_arbiter.carpool_exp_registry import CarpoolExpRegistryService
from carpool_ab_arbiter.core import AllocationBudgetError, BucketBoundaryError, RegistryConflictError


class TestCarpoolExpRegistry(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.registry = CarpoolExpRegistryService(Path(self._tmp.name) / "reg.db")
        self.snap = self.registry.ensure_initialized()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_initialized_layers_sum_to_10000_bps(self) -> None:
        self.assertEqual(len(self.snap.layers), 2)
        for ly in self.snap.layers:
            self.assertEqual(sum(a.width_bps for a in ly.arms), 10000)

    def test_half_open_bucket_boundary_overlap_and_gap_rejected(self) -> None:
        """overlapping or gapped [low_bps, high_bps) ranges raise BucketBoundaryError."""
        overlap_layer = {
            "layer_id": "layer_overlap",
            "layer_order": 3,
            "salt": "s_ov",
            "arms": [
                {"arm_id": "a1", "low_bps": 0, "high_bps": 5001, "is_baseline": True},
                {"arm_id": "a2", "low_bps": 5000, "high_bps": 9999, "is_baseline": False},
            ],
        }
        with self.assertRaises((BucketBoundaryError, AllocationBudgetError)):
            self.registry.publish_layer(overlap_layer, expected_revision=0)

        gap_layer = {
            "layer_id": "layer_gap",
            "layer_order": 3,
            "salt": "s_gap",
            "arms": [
                {"arm_id": "a1", "low_bps": 100, "high_bps": 5100, "is_baseline": True},
                {"arm_id": "a2", "low_bps": 5100, "high_bps": 10100, "is_baseline": False},
            ],
        }
        with self.assertRaises(BucketBoundaryError):
            self.registry.publish_layer(gap_layer, expected_revision=0)

    def test_layer_allocation_must_equal_10000_bps(self) -> None:
        """layer arm widths summing to != 10000 bps raise AllocationBudgetError."""
        under_layer = {
            "layer_id": "layer_under",
            "layer_order": 4,
            "salt": "s_under",
            "arms": [
                {"arm_id": "a1", "low_bps": 0, "high_bps": 4500, "is_baseline": True},
                {"arm_id": "a2", "low_bps": 4500, "high_bps": 9500, "is_baseline": False},
            ],
        }
        with self.assertRaises(AllocationBudgetError):
            self.registry.publish_layer(under_layer, expected_revision=0)

    def test_half_open_exact_boundary_membership(self) -> None:
        """[0, 5000) excludes 5000 while [5000, 8000) includes 5000."""
        ly = self.registry.get_layer("layer_seat_pricing")
        self.assertTrue(ly.arms[0].contains_bps(4999))
        self.assertFalse(ly.arms[0].contains_bps(5000))
        self.assertTrue(ly.arms[1].contains_bps(5000))

    def test_optimistic_revision_conflict_rejected(self) -> None:
        layer_patch = {
            "layer_id": "layer_seat_pricing",
            "layer_order": 1,
            "salt": "salt_seat_pricing_2026",
            "arms": [
                {"arm_id": "control_base", "low_bps": 0, "high_bps": 5000, "is_baseline": True},
                {"arm_id": "treat_dynamic_split", "low_bps": 5000, "high_bps": 10000, "is_baseline": False},
            ],
        }
        with self.assertRaises(RegistryConflictError):
            self.registry.publish_layer(layer_patch, expected_revision=99)

    def test_valid_publish_changes_global_config_hash(self) -> None:
        old_hash = self.snap.global_config_hash
        new_snap = self.registry.publish_layer(
            {
                "layer_id": "layer_seat_pricing",
                "layer_order": 1,
                "salt": "salt_seat_pricing_2026",
                "arms": [
                    {"arm_id": "control_base", "low_bps": 0, "high_bps": 4000, "is_baseline": True},
                    {"arm_id": "treat_dynamic_split", "low_bps": 4000, "high_bps": 10000, "is_baseline": False},
                ],
            },
            expected_revision=1,
        )
        self.assertNotEqual(new_snap.global_config_hash, old_hash)


if __name__ == "__main__":
    unittest.main()
