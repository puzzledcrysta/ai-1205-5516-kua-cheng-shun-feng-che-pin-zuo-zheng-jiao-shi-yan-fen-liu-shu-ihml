from __future__ import annotations

import math
from typing import Sequence

from carpool_ab_arbiter.carpool_exp_registry.contracts import ExperimentLayerSpec
from .contracts import ArmSrmBreakdown, SrmEvaluationReport


def stable_softmax_probs(logits: Sequence[float]) -> list[float]:
    """Max-shifted softmax immune to +-500 overflow/underflow using math.fsum."""
    if not logits:
        return []
    vals = [float(x) for x in logits]
    peak = max(vals)
    shifted_exp = [math.exp(max(-700.0, v - peak)) for v in vals]
    denom = math.fsum(shifted_exp)
    if denom <= 0.0:
        uniform = 1.0 / len(vals)
        return [uniform for _ in vals]
    return [e / denom for e in shifted_exp]


def stable_log_sum_exp(logits: Sequence[float]) -> float:
    if not logits:
        return 0.0
    vals = [float(x) for x in logits]
    peak = max(vals)
    acc = math.fsum(math.exp(max(-700.0, v - peak)) for v in vals)
    return peak + math.log(acc)


def evaluate_layer_srm(
    layer: ExperimentLayerSpec,
    observed_counts: dict[str, int],
    chi2_critical: float = 10.8276,
    use_logit_weights: bool = False,
) -> SrmEvaluationReport:
    """Compute Pearson Chi-Square and G-test SRM diagnostics with zero-exposure safety."""
    arm_ids = [a.arm_id for a in layer.arms]
    total_obs = sum(max(0, int(observed_counts.get(aid, 0))) for aid in arm_ids)
    zero_arms = [aid for aid in arm_ids if max(0, int(observed_counts.get(aid, 0))) == 0]

    if total_obs <= 0 or not arm_ids:
        return SrmEvaluationReport(
            layer_id=layer.layer_id,
            total_observed=0,
            chi2_statistic=0.0,
            g_test_statistic=0.0,
            chi2_critical=chi2_critical,
            srm_detected=False,
            status="ZERO_EXPOSURE_WINDOW",
            zero_div_guarded=True,
            zero_exposure_arms=zero_arms,
            arms=[],
        )

    if use_logit_weights:
        logits = [math.log(max(1, a.width_bps)) + a.logit_bias for a in layer.arms]
        expected_shares = stable_softmax_probs(logits)
    else:
        total_w = sum(a.width_bps for a in layer.arms)
        expected_shares = [a.width_bps / total_w for a in layer.arms]

    chi2_terms: list[float] = []
    g_terms: list[float] = []
    breakdowns: list[ArmSrmBreakdown] = []

    for arm, exp_share in zip(layer.arms, expected_shares):
        obs = max(0, int(observed_counts.get(arm.arm_id, 0)))
        exp_cnt = total_obs * exp_share
        obs_share = obs / total_obs
        if exp_cnt <= 0.0:
            chi_c = 0.0
            g_c = 0.0
        else:
            diff = obs - exp_cnt
            chi_c = (diff * diff) / exp_cnt
            g_c = 2.0 * obs * math.log(obs / exp_cnt) if obs > 0 else 0.0
        chi2_terms.append(chi_c)
        g_terms.append(g_c)
        breakdowns.append(
            ArmSrmBreakdown(
                arm_id=arm.arm_id,
                observed_count=obs,
                expected_count=round(exp_cnt, 4),
                expected_share=round(exp_share, 6),
                observed_share=round(obs_share, 6),
                chi2_component=round(chi_c, 6),
                g_component=round(g_c, 6),
            )
        )

    chi2_val = max(0.0, math.fsum(chi2_terms))
    g_val = max(0.0, math.fsum(g_terms))
    detected = chi2_val >= chi2_critical
    status = "SRM_ALERT" if detected else ("ZERO_ARM_WARNING" if zero_arms else "BALANCED")

    return SrmEvaluationReport(
        layer_id=layer.layer_id,
        total_observed=total_obs,
        chi2_statistic=round(chi2_val, 6),
        g_test_statistic=round(g_val, 6),
        chi2_critical=chi2_critical,
        srm_detected=detected,
        status=status,
        zero_div_guarded=bool(zero_arms),
        zero_exposure_arms=zero_arms,
        arms=breakdowns,
    )
