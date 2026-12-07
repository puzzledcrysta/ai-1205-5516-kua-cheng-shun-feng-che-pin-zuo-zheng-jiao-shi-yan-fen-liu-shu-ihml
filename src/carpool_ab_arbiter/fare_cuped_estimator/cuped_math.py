from __future__ import annotations

import math
from typing import Any, Sequence

from .contracts import ArmCupedMetrics, CupedComparisonReport


def welford_bivariate_stats(xs: Sequence[float], ys: Sequence[float]) -> tuple[float, float, float, float, float]:
    """Single-pass Welford mean, variance, and covariance immune to 1e5 offsets."""
    n = 0
    mean_x = 0.0
    mean_y = 0.0
    m2_x = 0.0
    m2_y = 0.0
    c_xy = 0.0

    for rx, ry in zip(xs, ys):
        x = float(rx)
        y = float(ry)
        n += 1
        dx = x - mean_x
        dy = y - mean_y
        mean_x += dx / n
        mean_y += dy / n
        dx2 = x - mean_x
        dy2 = y - mean_y
        m2_x += dx * dx2
        m2_y += dy * dy2
        c_xy += dx * dy2

    if n <= 1:
        return mean_x, mean_y, 0.0, 0.0, 0.0
    return mean_x, mean_y, max(0.0, m2_x / n), max(0.0, m2_y / n), c_xy / n


def welford_univariate_mean_var(values: Sequence[float]) -> tuple[float, float]:
    n = 0
    mean = 0.0
    m2 = 0.0
    for raw in values:
        x = float(raw)
        n += 1
        d1 = x - mean
        mean += d1 / n
        d2 = x - mean
        m2 += d1 * d2
    if n <= 1:
        return mean, 0.0
    return mean, max(0.0, m2 / n)


def filter_causal_covariates(
    observations: Sequence[dict[str, Any]],
    assign_ts: int,
) -> tuple[list[dict[str, Any]], int]:
    """Reject post-assignment covariates where covariate_ts >= assign_ts."""
    clean: list[dict[str, Any]] = []
    rejected = 0
    for obs in observations:
        cov_ts = obs.get("covariate_ts")
        if cov_ts is None or isinstance(cov_ts, bool) or int(cov_ts) >= int(assign_ts):
            rejected += 1
            continue
        post_val = obs.get("post_fare_cents")
        pre_val = obs.get("pre_fare_cents")
        if post_val is None or pre_val is None:
            rejected += 1
            continue
        fp = float(post_val)
        fr = float(pre_val)
        if not (math.isfinite(fp) and math.isfinite(fr)):
            rejected += 1
            continue
        clean.append(dict(obs))
    return clean, rejected


def compute_cuped_comparison(
    observations: Sequence[dict[str, Any]],
    control_arm: str,
    treatment_arm: str,
    assign_ts: int,
    cuped_eps: float = 1e-9,
) -> CupedComparisonReport:
    """Compute CUPED variance-reduced lift with anti-leakage and zero-exposure guards."""
    clean_obs, leakage_rejected = filter_causal_covariates(observations, assign_ts=assign_ts)

    ctrl_rows = [o for o in clean_obs if str(o.get("arm_id")) == control_arm]
    treat_rows = [o for o in clean_obs if str(o.get("arm_id")) == treatment_arm]

    if not ctrl_rows or not treat_rows:
        return CupedComparisonReport(
            control_arm=control_arm,
            treatment_arm=treatment_arm,
            theta=0.0,
            pooled_pre_mean=0.0,
            raw_lift=0.0,
            cuped_lift=0.0,
            leakage_rejected_count=leakage_rejected,
            status="ZERO_EXPOSURE_ARM",
            zero_div_guarded=True,
            arms=[],
        )

    pooled_rows = ctrl_rows + treat_rows
    pooled_x = [float(o["pre_fare_cents"]) for o in pooled_rows]
    pooled_y = [float(o["post_fare_cents"]) for o in pooled_rows]
    mean_x, _, var_x, _, cov_xy = welford_bivariate_stats(pooled_x, pooled_y)

    if var_x <= 1e-12:
        theta = 0.0
    else:
        theta = cov_xy / (var_x + cuped_eps)

    arm_metrics: list[ArmCupedMetrics] = []
    for arm_name, rows in ((control_arm, ctrl_rows), (treatment_arm, treat_rows)):
        ys = [float(o["post_fare_cents"]) for o in rows]
        xs = [float(o["pre_fare_cents"]) for o in rows]
        raw_mu, raw_var = welford_univariate_mean_var(ys)
        y_adj = [y - theta * (x - mean_x) for x, y in zip(xs, ys)]
        adj_mu, adj_var = welford_univariate_mean_var(y_adj)
        vr_pct = ((raw_var - adj_var) / raw_var * 100.0) if raw_var > 1e-12 else 0.0
        arm_metrics.append(
            ArmCupedMetrics(
                arm_id=arm_name,
                sample_count=len(rows),
                raw_mean=round(raw_mu, 6),
                raw_variance=round(raw_var, 6),
                cuped_mean=round(adj_mu, 6),
                cuped_variance=round(adj_var, 6),
                variance_reduction_pct=round(vr_pct, 4),
            )
        )

    ctrl_m, treat_m = arm_metrics[0], arm_metrics[1]
    return CupedComparisonReport(
        control_arm=control_arm,
        treatment_arm=treatment_arm,
        theta=round(theta, 6),
        pooled_pre_mean=round(mean_x, 6),
        raw_lift=round(treat_m.raw_mean - ctrl_m.raw_mean, 6),
        cuped_lift=round(treat_m.cuped_mean - ctrl_m.cuped_mean, 6),
        leakage_rejected_count=leakage_rejected,
        status="OK",
        zero_div_guarded=(var_x <= 1e-12),
        arms=arm_metrics,
    )
