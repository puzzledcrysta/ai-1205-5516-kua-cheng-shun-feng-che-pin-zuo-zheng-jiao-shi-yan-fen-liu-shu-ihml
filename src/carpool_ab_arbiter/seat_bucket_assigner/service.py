from __future__ import annotations

from carpool_ab_arbiter.carpool_exp_registry.contracts import RegistrySnapshot
from carpool_ab_arbiter.ride_layer_router.contracts import LayerRoutePlan
from .contracts import RideBucketDecision
from .salted_hasher import assign_ride_across_layers, compute_salted_bps


class SeatBucketAssignerService:
    """Assigns carpool rides to orthogonal buckets with config_hash-invalidated cache."""

    def __init__(self) -> None:
        self._active_hash: str | None = None
        self._cache_epoch: int = 0
        self._decision_cache: dict[tuple[str, str, str], RideBucketDecision] = {}
        self._rule_attribution: str = ""

    @property
    def cache_epoch(self) -> int:
        return self._cache_epoch

    def bind_rule_attribution(self, rule_signature: str) -> None:
        """Attach the active rule set to the assignment cache key.

        A rule update (new/changed overrides) invalidates prior attributions even
        when the passenger still hashes into the same bucket arm; the ledger then
        records which rule this *order* matched.
        """
        if self._rule_attribution != rule_signature:
            self._decision_cache.clear()
            self._rule_attribution = rule_signature
            self._cache_epoch += 1

    def invalidate_on_config_hash(self, global_config_hash: str) -> bool:
        if self._active_hash != global_config_hash:
            self._decision_cache.clear()
            self._active_hash = global_config_hash
            self._cache_epoch += 1
            return True
        return False

    def assign_ride(
        self,
        request_id: str,
        passenger_id: str,
        corridor: str,
        snapshot: RegistrySnapshot,
        route_plan: LayerRoutePlan,
        computed_ms: int | None = None,
    ) -> RideBucketDecision:
        self.invalidate_on_config_hash(snapshot.global_config_hash)
        directive_sig = "|".join(
            f"{d.layer_id}:{d.forced_arm}:{d.winning_rule_id}:{int(d.breaker_fallback)}:"
            f"{','.join(d.tripped_arms)}"
            for d in route_plan.directives
        )
        key = (
            snapshot.global_config_hash,
            self._rule_attribution,
            f"{passenger_id}:{corridor}:{directive_sig}",
        )
        hit = self._decision_cache.get(key)
        if hit is not None:
            return RideBucketDecision(
                request_id=request_id,
                passenger_id=hit.passenger_id,
                corridor=hit.corridor,
                global_config_hash=hit.global_config_hash,
                cache_epoch=self._cache_epoch,
                served_from_cache=True,
                assignments=hit.assignments,
                decision_status=hit.decision_status,
                computed_ms=hit.computed_ms,
                adjudication=hit.adjudication,
                replayed=hit.replayed,
            )

        decision = assign_ride_across_layers(
            request_id=request_id,
            passenger_id=passenger_id,
            corridor=corridor,
            snapshot=snapshot,
            route_plan=route_plan,
            cache_epoch=self._cache_epoch,
            served_from_cache=False,
            computed_ms=computed_ms,
        )
        self._decision_cache[key] = decision
        return decision

    def preview_bucket_distribution(
        self,
        layer_id: str,
        snapshot: RegistrySnapshot,
        passenger_ids: list[str],
        corridor: str = "BJ-TJ",
    ) -> dict[str, int]:
        layer = next(ly for ly in snapshot.layers if ly.layer_id == layer_id)
        counts = {a.arm_id: 0 for a in layer.arms}
        for pid in passenger_ids:
            slot = compute_salted_bps(layer.salt, pid, corridor)
            for arm in layer.arms:
                if arm.contains_bps(slot):
                    counts[arm.arm_id] += 1
                    break
        return counts
