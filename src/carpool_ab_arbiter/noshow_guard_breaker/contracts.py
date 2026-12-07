from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TrippedArmState:
    trip_key: str
    layer_id: str
    arm_id: str
    tripped: bool
    noshow_rate: float
    sample_count: int
    reason: str
    config_hash: str
    tripped_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "trip_key": self.trip_key,
            "layer_id": self.layer_id,
            "arm_id": self.arm_id,
            "tripped": self.tripped,
            "noshow_rate": self.noshow_rate,
            "sample_count": self.sample_count,
            "reason": self.reason,
            "config_hash": self.config_hash,
            "tripped_ms": self.tripped_ms,
        }


@dataclass(frozen=True)
class BreakerEvalOutcome:
    state: TrippedArmState
    action_taken: str
    fallback_target_arm: str
    new_global_config_hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.to_dict(),
            "action_taken": self.action_taken,
            "fallback_target_arm": self.fallback_target_arm,
            "new_global_config_hash": self.new_global_config_hash,
        }
