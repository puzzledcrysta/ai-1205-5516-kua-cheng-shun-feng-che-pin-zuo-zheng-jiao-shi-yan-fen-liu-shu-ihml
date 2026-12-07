from __future__ import annotations

from typing import Sequence

from carpool_ab_arbiter.carpool_exp_registry.contracts import ExperimentLayerSpec
from .contracts import SrmEvaluationReport
from .srm_statistics import evaluate_layer_srm, stable_log_sum_exp, stable_softmax_probs


class CarpoolSrmDetectorService:
    """Evaluates Sample Ratio Mismatch and numerically stable softmax priors."""

    def __init__(self, chi2_critical: float = 10.8276) -> None:
        self.chi2_critical = float(chi2_critical)

    def check_srm(
        self,
        layer: ExperimentLayerSpec,
        observed_counts: dict[str, int],
        use_logit_weights: bool = False,
    ) -> SrmEvaluationReport:
        return evaluate_layer_srm(
            layer=layer,
            observed_counts=observed_counts,
            chi2_critical=self.chi2_critical,
            use_logit_weights=use_logit_weights,
        )

    def normalize_arm_logits(self, logits: Sequence[float]) -> list[float]:
        return stable_softmax_probs(logits)

    def log_partition(self, logits: Sequence[float]) -> float:
        return stable_log_sum_exp(logits)
