from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from carpool_ab_arbiter import CarpoolAbEngine
from carpool_ab_arbiter.carpool_exp_registry import CarpoolExpRegistryService
from carpool_ab_arbiter.noshow_guard_breaker import NoshowGuardBreakerService
from carpool_ab_arbiter.ride_layer_router import RideLayerRouterService
from carpool_ab_arbiter.seat_bucket_assigner import SeatBucketAssignerService
from carpool_ab_arbiter.seat_bucket_assigner.salted_hasher import compute_salted_bps

TRIP_ARM = "treat_dynamic_split"
BASELINE_ARM = "control_base"
LAYER = "layer_seat_pricing"
DEFAULT_SEAT_ARMS = [
    ("control_base", 0, 5000),
    (TRIP_ARM, 5000, 8000),
    ("treat_early_bird", 8000, 10000),
]


def _request(req_id: str, pax_id: str, corridor: str = "BJ-TJ", overrides=None) -> dict:
    return {
        "request_id": req_id,
        "passenger_id": pax_id,
        "corridor": corridor,
        "overrides": overrides or [],
    }


def _passenger_hashing_into(arm_id: str, corridor: str = "BJ-TJ", salt: str = "salt_seat_pricing_2026") -> str:
    for i in range(5000):
        pax = f"pax_race_{i}"
        bps = compute_salted_bps(salt, pax, corridor)
        for candidate, low, high in DEFAULT_SEAT_ARMS:
            if candidate == arm_id and low <= bps < high:
                return pax
    raise AssertionError("no passenger found")


class TestExposureDecisionAudit(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "exposure.db"
        self.engine = CarpoolAbEngine(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _trip_treatment_arm(self) -> str:
        out = self.engine.evaluate_noshow_breaker(
            {
                "layer_id": LAYER,
                "arm_id": TRIP_ARM,
                "completed_rides": 150,
                "noshow_rides": 36,
                "reason": "spike",
            }
        )
        self.assertTrue(out["state"]["tripped"])
        return out["new_global_config_hash"]

    # 1) every order leaves one lookupable exposure decision
    def test_each_order_persists_lookupable_exposure(self) -> None:
        res = self.engine.assign_ride_request(_request("order_1", "pax_10086"))
        self.assertTrue(res["exposure_created"])
        entry = self.engine.ledger.entry_for_config("order_1", res["decision"]["global_config_hash"])
        self.assertIsNotNone(entry)
        self.assertEqual(entry.request_id, "order_1")
        # rule attribution is recorded on the exposure itself
        winning_rules = [a["winning_rule_id"] for a in entry.assignments]
        self.assertIn("HASH_BUCKET_DEFAULT", winning_rules)
        self.assertEqual(len(self.engine.ledger.list_entries(request_id="order_1")), 1)

    # 2) after a trip, a newly accepted order never lands in the disabled arm
    def test_new_order_after_trip_never_enters_disabled_arm(self) -> None:
        self._trip_treatment_arm()
        pax = _passenger_hashing_into(TRIP_ARM)
        res = self.engine.assign_ride_request(_request("order_after_trip", pax))
        seat = next(a for a in res["decision"]["assignments"] if a["layer_id"] == LAYER)
        self.assertEqual(seat["selected_arm"], BASELINE_ARM)
        self.assertTrue(seat["was_tripped_fallback"])
        self.assertTrue(res["exposure_created"])

    # 3) a confirmed decision stays re-claimable after the breaker trips
    def test_confirmed_decision_replayable_after_trip(self) -> None:
        pax = _passenger_hashing_into(TRIP_ARM)
        first = self.engine.assign_ride_request(_request("order_confirmed", pax))
        confirmed_arm = next(
            a["selected_arm"] for a in first["decision"]["assignments"] if a["layer_id"] == LAYER
        )
        self.assertEqual(confirmed_arm, TRIP_ARM)

        self._trip_treatment_arm()

        replay = self.engine.replay_decision("order_confirmed")
        self.assertIsNotNone(replay)
        self.assertTrue(replay["replayed"])
        self.assertFalse(replay["exposure_created"])
        seat = next(a for a in replay["decision"]["assignments"] if a["layer_id"] == LAYER)
        self.assertEqual(seat["selected_arm"], TRIP_ARM)
        self.assertEqual(
            replay["ledger_entry"]["decision_status"], first["ledger_entry"]["decision_status"]
        )
        self.assertEqual(len(self.engine.ledger.list_entries(request_id="order_confirmed")), 1)

    # 4) a computed-but-uncommitted decision is adjudicated by the system at commit
    def test_uncommitted_decision_adjudicated_when_trip_races_commit(self) -> None:
        registry = CarpoolExpRegistryService(self.db_path)
        breaker = NoshowGuardBreakerService(self.db_path, registry, noshow_threshold=0.12, min_samples=20)
        router = RideLayerRouterService()
        assigner = SeatBucketAssignerService()
        ledger = self.engine.ledger

        pax = _passenger_hashing_into(TRIP_ARM)
        snap = registry.snapshot()
        plan = router.build_route_plan("order_race", snap, [], breaker.active_trips())
        decision = assigner.assign_ride("order_race", pax, "BJ-TJ", snap, plan)
        seat = next(a for a in decision.assignments if a.layer_id == LAYER)
        self.assertEqual(seat.selected_arm, TRIP_ARM)

        # breaker trips before the decision is written to the ledger
        trip_out = breaker.evaluate_arm(LAYER, TRIP_ARM, completed_rides=150, noshow_rides=36)
        self.assertTrue(trip_out.state.tripped)

        entry = ledger.record_decision(decision)
        seat_row = next(a for a in entry.assignments if a["layer_id"] == LAYER)
        self.assertEqual(seat_row["selected_arm"], BASELINE_ARM)
        self.assertTrue(seat_row["was_tripped_fallback"])
        self.assertEqual(entry.decision_status, "ADJUDICATED_TO_BASELINE")
        self.assertIn("BREAKER_TRIP_RACE_AT_COMMIT", entry.adjudication)
        self.assertEqual(entry.config_hash, registry.snapshot().global_config_hash)

    # 5) passenger whitelist + corridor rule both hit; actual baseline counts as fallback
    def test_passenger_and_corridor_conflict_baseline_booked_as_fallback(self) -> None:
        overrides = [
            {"rule_id": "corridor_vip", "scope": "corridor", "layer_id": LAYER, "target_arm": TRIP_ARM},
            {"rule_id": "pax_pin", "scope": "passenger", "layer_id": LAYER, "target_arm": BASELINE_ARM},
        ]
        self._trip_treatment_arm()
        res = self.engine.assign_ride_request(_request("order_conflict", "pax_conflict", overrides=overrides))
        seat = next(a for a in res["decision"]["assignments"] if a["layer_id"] == LAYER)
        self.assertEqual(seat["selected_arm"], BASELINE_ARM)
        self.assertTrue(seat["was_tripped_fallback"])
        self.assertTrue(seat["winning_rule_id"].startswith("breaker_block:"))
        summary = self.engine.ledger.summarize()
        self.assertGreaterEqual(summary.tripped_fallbacks, 1)

    # 6) concurrent retries of the same order never double-count exposure
    def test_concurrent_retries_do_not_double_count_exposure(self) -> None:
        payload = _request("order_retry", "pax_retry")
        barrier = threading.Barrier(6)
        results: list[dict] = []
        lock = threading.Lock()

        def worker() -> None:
            engine = CarpoolAbEngine(self.db_path)
            barrier.wait()
            out = engine.assign_ride_request(payload)
            with lock:
                results.append(out)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        self.assertEqual(len(results), 6)
        entries = self.engine.ledger.list_entries(request_id="order_retry")
        self.assertEqual(len(entries), 1)
        self.assertEqual(self.engine.ledger.summarize().total_decisions, 1)
        self.assertEqual(sum(1 for r in results if r["exposure_created"]), 1)

    # 7) rule update invalidates old attribution; same arm still records this order's rule
    def test_rule_update_reattributes_even_when_arm_is_unchanged(self) -> None:
        pax = _passenger_hashing_into(TRIP_ARM)
        baseline_order = self.engine.assign_ride_request(_request("order_hash", pax))
        hash_rule = next(
            a["winning_rule_id"]
            for a in baseline_order["decision"]["assignments"]
            if a["layer_id"] == LAYER
        )
        self.assertEqual(hash_rule, "HASH_BUCKET_DEFAULT")

        override = [{"rule_id": "rule_v2", "scope": "passenger", "layer_id": LAYER, "target_arm": TRIP_ARM}]
        pinned_order = self.engine.assign_ride_request(_request("order_pinned", pax, overrides=override))
        pinned = next(
            a for a in pinned_order["decision"]["assignments"] if a["layer_id"] == LAYER
        )
        self.assertEqual(pinned["selected_arm"], TRIP_ARM)  # same arm as the hashed order
        self.assertEqual(pinned["winning_rule_id"], "rule_v2")  # but a different rule is recorded
        entry = self.engine.ledger.entry_for_config(
            "order_pinned", pinned_order["decision"]["global_config_hash"]
        )
        self.assertEqual(
            next(a["winning_rule_id"] for a in entry.assignments if a["layer_id"] == LAYER),
            "rule_v2",
        )

        # a layer republish (rule update) invalidates matching caches
        epoch_before = self.engine.assigner.cache_epoch
        self.engine.publish_layer_config(
            {
                "layer_id": LAYER,
                "layer_order": 1,
                "salt": "salt_seat_pricing_2026_v3",
                "arms": [
                    {"arm_id": BASELINE_ARM, "low_bps": 0, "high_bps": 5000, "is_baseline": True},
                    {"arm_id": TRIP_ARM, "low_bps": 5000, "high_bps": 10000, "is_baseline": False},
                ],
            },
            expected_revision=1,
        )
        self.assertGreater(self.engine.assigner.cache_epoch, epoch_before)
        fresh = self.engine.assign_ride_request(_request("order_fresh", pax))
        self.assertTrue(fresh["exposure_created"])
        self.assertNotEqual(
            fresh["decision"]["global_config_hash"],
            baseline_order["decision"]["global_config_hash"],
        )


if __name__ == "__main__":
    unittest.main()
