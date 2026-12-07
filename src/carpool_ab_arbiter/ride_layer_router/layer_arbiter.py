from __future__ import annotations

from typing import Sequence

from carpool_ab_arbiter.carpool_exp_registry.contracts import ExperimentLayerSpec, RegistrySnapshot
from carpool_ab_arbiter.noshow_guard_breaker.contracts import TrippedArmState
from .contracts import LayerDirective, LayerRoutePlan, OverrideRule

SCOPE_PRIORITY: dict[str, int] = {
    "breaker_trip": 300,
    "passenger": 200,
    "corridor": 100,
    "seat_tier": 50,
    "default": 10,
}


def scope_rank(scope: str) -> int:
    return SCOPE_PRIORITY.get(scope.strip().lower(), 10)


def arbitrate_layer_directives(
    request_id: str,
    snapshot: RegistrySnapshot,
    overrides: Sequence[OverrideRule],
    tripped_states: Sequence[TrippedArmState],
    cache_epoch: int = 1,
) -> LayerRoutePlan:
    """Resolve orthogonal layer directives with order-invariant precedence."""
    tripped_by_layer: dict[str, list[str]] = {}
    for trip in tripped_states:
        if trip.tripped:
            tripped_by_layer.setdefault(trip.layer_id, []).append(trip.arm_id)

    sorted_layers: list[ExperimentLayerSpec] = sorted(
        snapshot.layers,
        key=lambda ly: (ly.layer_order, ly.layer_id),
    )

    directives: list[LayerDirective] = []
    for layer in sorted_layers:
        tripped_arms = sorted(set(tripped_by_layer.get(layer.layer_id, [])))
        valid_arm_ids = {a.arm_id for a in layer.arms}
        baseline_id = layer.baseline_arm().arm_id

        candidates: list[tuple[int, str, str, str]] = []
        for ov in overrides:
            if ov.layer_id != layer.layer_id:
                continue
            if ov.target_arm not in valid_arm_ids:
                continue
            if ov.target_arm in tripped_arms:
                candidates.append((scope_rank("breaker_trip"), f"breaker_block:{ov.rule_id}", baseline_id, "breaker_trip"))
            else:
                candidates.append((scope_rank(ov.scope), ov.rule_id, ov.target_arm, ov.scope))

        # Sort strictly descending by precedence, then ascending rule_id & arm_id for total determinism
        candidates.sort(key=lambda item: (-item[0], item[1], item[2]))

        breaker_fallback = False
        if candidates:
            top_rank, win_rule, win_arm, win_scope = candidates[0]
            # A breaker block always resolves to the layer baseline.  Flag it so
            # the assignment lands in the ledger as a breaker fallback even
            # though the forced baseline arm itself is not in the tripped set.
            breaker_fallback = win_scope == "breaker_trip"
            notes: list[str] = []
            for rank, r_id, t_arm, sc in candidates[1:]:
                notes.append(f"suppressed:{r_id}({sc},rank={rank})->{t_arm}_by_{win_rule}(rank={top_rank})")
            forced_arm: str | None = win_arm
        else:
            win_rule = "HASH_BUCKET_DEFAULT"
            forced_arm = None
            notes = []

        directives.append(
            LayerDirective(
                layer_id=layer.layer_id,
                layer_order=layer.layer_order,
                salt=layer.salt,
                forced_arm=forced_arm,
                tripped_arms=tripped_arms,
                winning_rule_id=win_rule,
                conflict_notes=notes,
                breaker_fallback=breaker_fallback,
            )
        )

    return LayerRoutePlan(
        request_id=request_id,
        global_config_hash=snapshot.global_config_hash,
        cache_epoch=cache_epoch,
        directives=directives,
    )


def verify_layer_salt_orthogonality(layers: Sequence[ExperimentLayerSpec]) -> dict[str, object]:
    """Ensure distinct experiment layers do not reuse the same hashing salt."""
    seen_salts: dict[str, str] = {}
    collisions: list[str] = []
    for ly in layers:
        if ly.salt in seen_salts:
            collisions.append(f"{seen_salts[ly.salt]}=={ly.layer_id}:{ly.salt}")
        else:
            seen_salts[ly.salt] = ly.layer_id
    return {
        "layer_count": len(layers),
        "distinct_salts": len(seen_salts),
        "orthogonal": len(collisions) == 0,
        "collisions": collisions,
    }
