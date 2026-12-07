from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ArmBucketSpec:
    arm_id: str
    low_bps: int
    high_bps: int
    is_baseline: bool = False
    logit_bias: float = 0.0

    @property
    def width_bps(self) -> int:
        return self.high_bps - self.low_bps

    def contains_bps(self, bps_slot: int) -> bool:
        return self.low_bps <= bps_slot < self.high_bps

    def to_dict(self) -> dict[str, Any]:
        return {
            "arm_id": self.arm_id,
            "low_bps": self.low_bps,
            "high_bps": self.high_bps,
            "width_bps": self.width_bps,
            "is_baseline": self.is_baseline,
            "logit_bias": self.logit_bias,
        }


@dataclass(frozen=True)
class ExperimentLayerSpec:
    layer_id: str
    layer_order: int
    salt: str
    revision: int
    config_hash: str
    arms: list[ArmBucketSpec] = field(default_factory=list)
    updated_ms: int = 0

    def baseline_arm(self) -> ArmBucketSpec:
        for arm in self.arms:
            if arm.is_baseline:
                return arm
        return self.arms[0]

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer_id": self.layer_id,
            "layer_order": self.layer_order,
            "salt": self.salt,
            "revision": self.revision,
            "config_hash": self.config_hash,
            "arms": [a.to_dict() for a in self.arms],
            "updated_ms": self.updated_ms,
        }


@dataclass(frozen=True)
class RegistrySnapshot:
    global_config_hash: str
    layers: list[ExperimentLayerSpec] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "global_config_hash": self.global_config_hash,
            "layers": [ly.to_dict() for ly in self.layers],
        }
