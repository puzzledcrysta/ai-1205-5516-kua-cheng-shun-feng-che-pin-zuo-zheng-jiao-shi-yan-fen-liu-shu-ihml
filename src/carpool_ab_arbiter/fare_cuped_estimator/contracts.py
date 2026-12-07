from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ArmCupedMetrics:
    arm_id: str
    sample_count: int
    raw_mean: float
    raw_variance: float
    cuped_mean: float
    cuped_variance: float
    variance_reduction_pct: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "arm_id": self.arm_id,
            "sample_count": self.sample_count,
            "raw_mean": self.raw_mean,
            "raw_variance": self.raw_variance,
            "cuped_mean": self.cuped_mean,
            "cuped_variance": self.cuped_variance,
            "variance_reduction_pct": self.variance_reduction_pct,
        }


@dataclass(frozen=True)
class CupedComparisonReport:
    control_arm: str
    treatment_arm: str
    theta: float
    pooled_pre_mean: float
    raw_lift: float
    cuped_lift: float
    leakage_rejected_count: int
    status: str
    zero_div_guarded: bool
    arms: list[ArmCupedMetrics] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "control_arm": self.control_arm,
            "treatment_arm": self.treatment_arm,
            "theta": self.theta,
            "pooled_pre_mean": self.pooled_pre_mean,
            "raw_lift": self.raw_lift,
            "cuped_lift": self.cuped_lift,
            "leakage_rejected_count": self.leakage_rejected_count,
            "status": self.status,
            "zero_div_guarded": self.zero_div_guarded,
            "arms": [a.to_dict() for a in self.arms],
        }
