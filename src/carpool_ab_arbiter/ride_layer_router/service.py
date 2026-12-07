from __future__ import annotations

from typing import Any, Sequence

from carpool_ab_arbiter.carpool_exp_registry.contracts import RegistrySnapshot
from carpool_ab_arbiter.noshow_guard_breaker.contracts import TrippedArmState
from .contracts import LayerRoutePlan, OverrideRule
from .layer_arbiter import arbitrate_layer_directives, verify_layer_salt_orthogonality


class RideLayerRouterService:
    """Computes orthogonal carpool routing plans with config_hash cache invalidation."""

    def __init__(self) -> None:
        self._active_hash: str | None = None
        self._cache_epoch: int = 0
        self._compiled_plan_cache: dict[tuple[str, str], LayerRoutePlan] = {}

    @property
    def cache_epoch(self) -> int:
        return self._cache_epoch

    def invalidate_on_config_hash(self, global_config_hash: str) -> bool:
        """Clear routing cache when registry or breaker changes global_config_hash."""
        if self._active_hash != global_config_hash:
            self._compiled_plan_cache.clear()
            self._active_hash = global_config_hash
            self._cache_epoch += 1
            return True
        return False

    def build_route_plan(
        self,
        request_id: str,
        snapshot: RegistrySnapshot,
        raw_overrides: Sequence[dict[str, Any]] | Sequence[OverrideRule],
        tripped_states: Sequence[TrippedArmState],
    ) -> LayerRoutePlan:
        self.invalidate_on_config_hash(snapshot.global_config_hash)
        parsed_overrides: list[OverrideRule] = []
        for item in raw_overrides:
            if isinstance(item, OverrideRule):
                parsed_overrides.append(item)
            else:
                parsed_overrides.append(
                    OverrideRule(
                        rule_id=str(item.get("rule_id") or "rule"),
                        scope=str(item.get("scope") or "default"),
                        layer_id=str(item.get("layer_id") or ""),
                        target_arm=str(item.get("target_arm") or ""),
                    )
                )

        ov_sig = "|".join(
            sorted(f"{o.rule_id}:{o.scope}:{o.layer_id}:{o.target_arm}" for o in parsed_overrides)
        )
        key = (snapshot.global_config_hash, f"{request_id}:{ov_sig}")
        cached = self._compiled_plan_cache.get(key)
        if cached is not None:
            return cached

        plan = arbitrate_layer_directives(
            request_id=request_id,
            snapshot=snapshot,
            overrides=parsed_overrides,
            tripped_states=tripped_states,
            cache_epoch=self._cache_epoch,
        )
        self._compiled_plan_cache[key] = plan
        return plan

    def check_orthogonality(self, snapshot: RegistrySnapshot) -> dict[str, object]:
        return verify_layer_salt_orthogonality(snapshot.layers)
