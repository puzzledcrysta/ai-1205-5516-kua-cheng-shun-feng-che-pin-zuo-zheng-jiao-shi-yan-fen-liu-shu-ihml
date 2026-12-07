from __future__ import annotations

import hashlib
import time
from typing import Any, Sequence

from carpool_ab_arbiter.carpool_exp_registry.contracts import ArmBucketSpec, ExperimentLayerSpec, RegistrySnapshot
from carpool_ab_arbiter.core import BucketBoundaryError
from carpool_ab_arbiter.ride_layer_router.contracts import LayerDirective, LayerRoutePlan
from .contracts import LayerBucketAssignment, RideBucketDecision

TOTAL_BPS_SLOTS = 10000


def compute_salted_bps(salt: str, passenger_id: str, corridor: str) -> int:
    """Deterministic salted BLAKE2b hash mapped uniformly into [0, 10000) bps."""
    material = f"{salt}|{passenger_id}|{corridor}".encode("utf-8")
    digest = hashlib.blake2b(material, digest_size=8).digest()
    raw_int = int.from_bytes(digest, byteorder="big", signed=False)
    return raw_int % TOTAL_BPS_SLOTS


def match_arm_half_open(arms: Sequence[ArmBucketSpec], bps_slot: int) -> ArmBucketSpec:
    """Match bps_slot against half-open [low_bps, high_bps) ranges."""
    if bps_slot < 0 or bps_slot >= TOTAL_BPS_SLOTS:
        raise BucketBoundaryError(f"Bucket slot {bps_slot} outside [0, {TOTAL_BPS_SLOTS})")
    for arm in arms:
        if arm.low_bps <= bps_slot < arm.high_bps:
            return arm
    raise BucketBoundaryError(f"No arm covers bucket slot {bps_slot}")


def assign_ride_across_layers(
    request_id: str,
    passenger_id: str,
    corridor: str,
    snapshot: RegistrySnapshot,
    route_plan: LayerRoutePlan,
    cache_epoch: int = 1,
    served_from_cache: bool = False,
    computed_ms: int | None = None,
) -> RideBucketDecision:
    layer_map: dict[str, ExperimentLayerSpec] = {ly.layer_id: ly for ly in snapshot.layers}
    assignments: list[LayerBucketAssignment] = []

    for directive in route_plan.directives:
        layer = layer_map[directive.layer_id]
        bps_slot = compute_salted_bps(directive.salt, passenger_id, corridor)
        baseline_id = layer.baseline_arm().arm_id
        tripped_set = set(directive.tripped_arms)

        if directive.forced_arm is not None:
            if directive.forced_arm in tripped_set or directive.breaker_fallback:
                selected = baseline_id
                mode = "BREAKER_TRIPPED_OVERRIDE_TO_BASELINE"
                tripped_fb = True
            else:
                selected = directive.forced_arm
                mode = "OVERRIDE_DIRECTIVE"
                tripped_fb = False
        else:
            matched = match_arm_half_open(layer.arms, bps_slot)
            if matched.arm_id in tripped_set:
                selected = baseline_id
                mode = "BREAKER_TRIPPED_TO_BASELINE"
                tripped_fb = True
            else:
                selected = matched.arm_id
                mode = "SALTED_HASH_BUCKET"
                tripped_fb = False

        assignments.append(
            LayerBucketAssignment(
                layer_id=layer.layer_id,
                bucket_bps=bps_slot,
                selected_arm=selected,
                assignment_mode=mode,
                was_tripped_fallback=tripped_fb,
                winning_rule_id=directive.winning_rule_id,
            )
        )

    return RideBucketDecision(
        request_id=request_id,
        passenger_id=passenger_id,
        corridor=corridor,
        global_config_hash=snapshot.global_config_hash,
        cache_epoch=cache_epoch,
        served_from_cache=served_from_cache,
        assignments=assignments,
        computed_ms=int(computed_ms if computed_ms is not None else time.time() * 1000),
    )


def rebuild_decision_from_ledger(entry: Any, served_from_cache: bool = True) -> RideBucketDecision:
    """Rehydrate a persisted exposure decision so a confirmed order can be replayed."""
    assignments = [
        LayerBucketAssignment(
            layer_id=str(a.get("layer_id")),
            bucket_bps=int(a.get("bucket_bps", 0)),
            selected_arm=str(a.get("selected_arm")),
            assignment_mode=str(a.get("assignment_mode", "")),
            was_tripped_fallback=bool(a.get("was_tripped_fallback", False)),
            winning_rule_id=str(a.get("winning_rule_id", "")),
        )
        for a in entry.assignments
    ]
    return RideBucketDecision(
        request_id=entry.request_id,
        passenger_id=entry.passenger_id,
        corridor=entry.corridor,
        global_config_hash=entry.config_hash,
        cache_epoch=entry.cache_epoch,
        served_from_cache=served_from_cache,
        assignments=assignments,
        decision_status=entry.decision_status,
        computed_ms=entry.computed_ms,
        adjudication=entry.adjudication,
        replayed=True,
    )
