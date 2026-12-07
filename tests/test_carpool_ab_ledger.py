from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from carpool_ab_arbiter.carpool_ab_ledger import CarpoolAbLedgerService
from carpool_ab_arbiter.seat_bucket_assigner.contracts import LayerBucketAssignment, RideBucketDecision


class TestCarpoolAbLedger(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "ledger.db"
        self.ledger = CarpoolAbLedgerService(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _sample_decision(self, req_id: str, corridor: str, hash_val: str, tripped: bool) -> RideBucketDecision:
        return RideBucketDecision(
            request_id=req_id,
            passenger_id=f"pax_{req_id}",
            corridor=corridor,
            global_config_hash=hash_val,
            cache_epoch=1,
            served_from_cache=False,
            assignments=[
                LayerBucketAssignment(
                    layer_id="layer_seat_pricing",
                    bucket_bps=5500,
                    selected_arm="control_base" if tripped else "treat_dynamic_split",
                    assignment_mode="BREAKER_TRIPPED_TO_BASELINE" if tripped else "SALTED_HASH_BUCKET",
                    was_tripped_fallback=tripped,
                    winning_rule_id="HASH_BUCKET_DEFAULT",
                )
            ],
        )

    def test_record_and_list_entries_in_sqlite_wal(self) -> None:
        dec = self._sample_decision("r1", "BJ-TJ", "hash_a", False)
        entry = self.ledger.record_decision(dec)
        self.assertGreater(entry.ledger_seq, 0)
        rows = self.ledger.list_entries(limit=10)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].request_id, "r1")

    def test_corridor_filter_and_breakdown(self) -> None:
        self.ledger.record_decision(self._sample_decision("r1", "BJ-TJ", "h1", False))
        self.ledger.record_decision(self._sample_decision("r2", "SH-SZ", "h1", False))
        self.ledger.record_decision(self._sample_decision("r3", "BJ-TJ", "h1", True))
        bj_rows = self.ledger.list_entries(limit=10, corridor="BJ-TJ")
        self.assertEqual(len(bj_rows), 2)
        breakdown = self.ledger.corridor_breakdown()
        self.assertEqual(breakdown, {"BJ-TJ": 2, "SH-SZ": 1})

    def test_summarize_tracks_tripped_fallbacks_and_distinct_hashes(self) -> None:
        self.ledger.record_decision(self._sample_decision("r1", "BJ-TJ", "hash_1", False))
        self.ledger.record_decision(self._sample_decision("r2", "BJ-TJ", "hash_2", True))
        summary = self.ledger.summarize()
        self.assertEqual(summary.total_decisions, 2)
        self.assertEqual(summary.tripped_fallbacks, 1)
        self.assertEqual(len(summary.distinct_config_hashes), 2)

    def test_export_snapshot_atomic_json(self) -> None:
        self.ledger.record_decision(self._sample_decision("r_exp", "GZ-ZH", "hash_x", False))
        out_path = Path(self._tmp.name) / "snap" / "ab_ledger.json"
        bundle = self.ledger.export_snapshot(out_path)
        self.assertTrue(out_path.is_file())
        parsed = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed["summary"]["total_decisions"], 1)
        self.assertEqual(bundle["entries"][0]["request_id"], "r_exp")

    def test_limit_caps_queried_entries(self) -> None:
        for i in range(5):
            self.ledger.record_decision(self._sample_decision(f"r_{i}", "BJ-TJ", "h", False))
        rows = self.ledger.list_entries(limit=3)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0].request_id, "r_4")

    def test_empty_ledger_summarizes_safely(self) -> None:
        summary = self.ledger.summarize()
        self.assertEqual(summary.total_decisions, 0)
        self.assertEqual(summary.tripped_fallbacks, 0)
        self.assertEqual(summary.distinct_config_hashes, [])


if __name__ == "__main__":
    unittest.main()
