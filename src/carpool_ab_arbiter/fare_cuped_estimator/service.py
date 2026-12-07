from __future__ import annotations

from typing import Any, Sequence

from .contracts import CupedComparisonReport
from .cuped_math import compute_cuped_comparison


class FareCupedEstimatorService:
    """Computes CUPED fare-lift estimates with causal covariate and zero-arm guards."""

    def __init__(self, cuped_eps: float = 1e-9) -> None:
        self.cuped_eps = float(cuped_eps)
        self._history: list[CupedComparisonReport] = []

    def estimate_lift(
        self,
        observations: Sequence[dict[str, Any]],
        control_arm: str,
        treatment_arm: str,
        assign_ts: int,
    ) -> CupedComparisonReport:
        report = compute_cuped_comparison(
            observations=observations,
            control_arm=control_arm,
            treatment_arm=treatment_arm,
            assign_ts=assign_ts,
            cuped_eps=self.cuped_eps,
        )
        self._history.append(report)
        if len(self._history) > 64:
            self._history = self._history[-64:]
        return report

    def evaluate_treatment_arms(
        self,
        observations: Sequence[dict[str, Any]],
        control_arm: str,
        treatment_arms: Sequence[str],
        assign_ts: int,
    ) -> list[CupedComparisonReport]:
        return [
            self.estimate_lift(observations, control_arm=control_arm, treatment_arm=t_arm, assign_ts=assign_ts)
            for t_arm in treatment_arms
        ]

    def summary_telemetry(self) -> dict[str, Any]:
        return {
            "evaluations_run": len(self._history),
            "zero_guarded_count": sum(1 for r in self._history if r.zero_div_guarded),
            "total_leakage_rejected": sum(r.leakage_rejected_count for r in self._history),
        }
