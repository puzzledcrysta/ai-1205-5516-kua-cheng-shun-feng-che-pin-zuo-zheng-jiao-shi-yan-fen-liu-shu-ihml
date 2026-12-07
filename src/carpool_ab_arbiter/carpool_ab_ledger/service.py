from __future__ import annotations

from pathlib import Path
from typing import Any

from carpool_ab_arbiter.core import ArbiterStoreConfig
from carpool_ab_arbiter.seat_bucket_assigner.contracts import RideBucketDecision
from .contracts import AbLedgerEntry, AbLedgerSummary, DecisionRecord
from .ledger_writer import (
    append_ab_decision,
    count_corridor_exposures,
    export_ab_ledger_snapshot,
    find_entry,
    query_ab_ledger,
    summarize_ab_ledger,
)


class CarpoolAbLedgerService:
    """Persists carpool A/B routing decisions and exports atomic ledger snapshots."""

    def __init__(self, db_path: str | Path) -> None:
        self.cfg = ArbiterStoreConfig.from_path(db_path)

    def record_decision(self, decision: RideBucketDecision) -> AbLedgerEntry:
        """Persist an exposure decision and return the authoritative ledger entry."""
        entry, _created = append_ab_decision(self.cfg, decision)
        return entry

    def record_decision_with_status(self, decision: RideBucketDecision) -> DecisionRecord:
        """Persist or replay an exposure decision; ``created`` tells whether an exposure was added."""
        entry, created = append_ab_decision(self.cfg, decision)
        return DecisionRecord(entry=entry, created=created)

    def latest_for_request(self, request_id: str) -> AbLedgerEntry | None:
        return find_entry(self.cfg, request_id)

    def entry_for_config(self, request_id: str, config_hash: str) -> AbLedgerEntry | None:
        return find_entry(self.cfg, request_id, config_hash=config_hash)

    def list_entries(
        self,
        limit: int = 50,
        corridor: str | None = None,
        request_id: str | None = None,
    ) -> list[AbLedgerEntry]:
        return query_ab_ledger(self.cfg, limit=limit, corridor=corridor, request_id=request_id)

    def corridor_breakdown(self) -> dict[str, int]:
        return count_corridor_exposures(self.cfg)

    def summarize(self, limit: int = 200) -> AbLedgerSummary:
        return summarize_ab_ledger(self.list_entries(limit=limit))

    def export_snapshot(self, output_path: str | Path, limit: int = 100) -> dict[str, Any]:
        return export_ab_ledger_snapshot(self.cfg, dest_path=output_path, limit=limit)
