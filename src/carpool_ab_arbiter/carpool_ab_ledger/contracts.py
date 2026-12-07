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
