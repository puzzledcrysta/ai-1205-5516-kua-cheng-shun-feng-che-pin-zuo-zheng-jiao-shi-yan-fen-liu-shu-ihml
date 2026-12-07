from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ArmSrmBreakdown:
    arm_id: str
    observed_count: int
    expected_count: float
    expected_share: float
    observed_share: float
    chi2_component: float
    g_component: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "arm_id": self.arm_id,
            "observed_count": self.observed_count,
            "expected_count": self.expected_count,
            "expected_share": self.expected_share,
            "observed_share": self.observed_share,
            "chi2_component": self.chi2_component,
            "g_component": self.g_component,
        }


@dataclass(frozen=True)
class SrmEvaluationReport:
    layer_id: str
    total_observed: int
    chi2_statistic: float
    g_test_statistic: float
    chi2_critical: float
    srm_detected: bool
    status: str
    zero_div_guarded: bool
    zero_exposure_arms: list[str] = field(default_factory=list)
    arms: list[ArmSrmBreakdown] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer_id": self.layer_id,
            "total_observed": self.total_observed,
            "chi2_statistic": self.chi2_statistic,
            "g_test_statistic": self.g_test_statistic,
            "chi2_critical": self.chi2_critical,
            "srm_detected": self.srm_detected,
            "status": self.status,
            "zero_div_guarded": self.zero_div_guarded,
            "zero_exposure_arms": list(self.zero_exposure_arms),
            "arms": [a.to_dict() for a in self.arms],
        }
