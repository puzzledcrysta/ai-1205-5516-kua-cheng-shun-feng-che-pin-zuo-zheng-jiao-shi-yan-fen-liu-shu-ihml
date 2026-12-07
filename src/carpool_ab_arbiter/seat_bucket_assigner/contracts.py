from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class LayerBucketAssignment:
    layer_id: str
    bucket_bps: int
    selected_arm: str
    assignment_mode: str
    was_tripped_fallback: bool
    winning_rule_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer_id": self.layer_id,
            "bucket_bps": self.bucket_bps,
            "selected_arm": self.selected_arm,
            "assignment_mode": self.assignment_mode,
            "was_tripped_fallback": self.was_tripped_fallback,
            "winning_rule_id": self.winning_rule_id,
        }


@dataclass(frozen=True)
class RideBucketDecision:
    request_id: str
    passenger_id: str
    corridor: str
    global_config_hash: str
    cache_epoch: int
    served_from_cache: bool
    assignments: list[LayerBucketAssignment] = field(default_factory=list)
    decision_status: str = "CONFIRMED"
    computed_ms: int = 0
    adjudication: str = ""
    replayed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "passenger_id": self.passenger_id,
            "corridor": self.corridor,
            "global_config_hash": self.global_config_hash,
            "cache_epoch": self.cache_epoch,
            "served_from_cache": self.served_from_cache,
            "assignments": [a.to_dict() for a in self.assignments],
            "decision_status": self.decision_status,
            "computed_ms": self.computed_ms,
            "adjudication": self.adjudication,
            "replayed": self.replayed,
        }
