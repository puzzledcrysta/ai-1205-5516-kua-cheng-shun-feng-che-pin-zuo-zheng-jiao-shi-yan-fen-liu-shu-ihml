from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AbLedgerEntry:
    ledger_seq: int
    request_id: str
    passenger_id: str
    corridor: str
    config_hash: str
    cache_epoch: int
    assignments: list[dict[str, Any]]
    created_ms: int
    decision_status: str = "CONFIRMED"
    computed_ms: int = 0
    adjudication: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ledger_seq": self.ledger_seq,
            "request_id": self.request_id,
            "passenger_id": self.passenger_id,
            "corridor": self.corridor,
            "config_hash": self.config_hash,
            "cache_epoch": self.cache_epoch,
            "assignments": [dict(a) for a in self.assignments],
            "created_ms": self.created_ms,
            "decision_status": self.decision_status,
            "computed_ms": self.computed_ms,
            "adjudication": self.adjudication,
        }


@dataclass(frozen=True)
class AbLedgerSummary:
    total_decisions: int
    tripped_fallbacks: int
    distinct_config_hashes: list[str] = field(default_factory=list)
    arm_exposure_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_decisions": self.total_decisions,
            "tripped_fallbacks": self.tripped_fallbacks,
            "distinct_config_hashes": list(self.distinct_config_hashes),
            "arm_exposure_counts": dict(self.arm_exposure_counts),
        }


@dataclass(frozen=True)
class DecisionRecord:
    """Result of an exposure-decision write.

    ``created`` is False for concurrent retries and replayed reads so callers can
    tell whether this call actually added an exposure to the ledger.
    """

    entry: AbLedgerEntry
    created: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.entry.to_dict(),
            "created": self.created,
        }
