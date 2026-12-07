from __future__ import annotations

from pathlib import Path

from carpool_ab_arbiter.carpool_exp_registry import CarpoolExpRegistryService
from carpool_ab_arbiter.core import ArbiterStoreConfig
from .breaker_state import (
    compute_noshow_rate,
    load_active_trips,
    load_all_breaker_states,
    record_breaker_transition,
)
from .contracts import BreakerEvalOutcome, TrippedArmState


class NoshowGuardBreakerService:
    """Monitors intercity carpool no-show rate and auto-trips arms to baseline."""

    def __init__(
        self,
        db_path: str | Path,
        registry: CarpoolExpRegistryService,
        noshow_threshold: float = 0.12,
        min_samples: int = 20,
    ) -> None:
        self.cfg = ArbiterStoreConfig.from_path(db_path)
        self.registry = registry
        self.noshow_threshold = float(noshow_threshold)
        self.min_samples = max(1, int(min_samples))

    def evaluate_arm(
        self,
        layer_id: str,
        arm_id: str,
        completed_rides: int,
        noshow_rides: int,
        reason: str = "noshow_guardrail",
    ) -> BreakerEvalOutcome:
        layer = self.registry.get_layer(layer_id)
        baseline_id = layer.baseline_arm().arm_id
        rate, zero_guarded = compute_noshow_rate(noshow_rides, completed_rides)

        if zero_guarded or completed_rides < self.min_samples:
            state = record_breaker_transition(
                self.cfg,
                layer_id=layer_id,
                arm_id=arm_id,
                tripped=False,
                noshow_rate=rate,
                sample_count=completed_rides,
                reason="INSUFFICIENT_SAMPLES_HOLD",
            )
            snap = self.registry.snapshot()
            return BreakerEvalOutcome(
                state=state,
                action_taken="HOLD_INSUFFICIENT_SAMPLES",
                fallback_target_arm=arm_id,
                new_global_config_hash=snap.global_config_hash,
            )

        if arm_id == baseline_id:
            state = record_breaker_transition(
                self.cfg,
                layer_id=layer_id,
                arm_id=arm_id,
                tripped=False,
                noshow_rate=rate,
                sample_count=completed_rides,
                reason="BASELINE_ARM_PROTECTED",
            )
            snap = self.registry.snapshot()
            return BreakerEvalOutcome(
                state=state,
                action_taken="BASELINE_EXEMPT",
                fallback_target_arm=baseline_id,
                new_global_config_hash=snap.global_config_hash,
            )

        should_trip = rate > self.noshow_threshold
        state = record_breaker_transition(
            self.cfg,
            layer_id=layer_id,
            arm_id=arm_id,
            tripped=should_trip,
            noshow_rate=rate,
            sample_count=completed_rides,
            reason=reason if should_trip else "HEALTHY_WITHIN_BUDGET",
        )
        snap = self.registry.snapshot()
        return BreakerEvalOutcome(
            state=state,
            action_taken="TRIPPED_TO_CONTROL" if should_trip else "HEALTHY_CONTINUE",
            fallback_target_arm=baseline_id if should_trip else arm_id,
            new_global_config_hash=snap.global_config_hash,
        )

    def reset_arm(self, layer_id: str, arm_id: str) -> BreakerEvalOutcome:
        layer = self.registry.get_layer(layer_id)
        state = record_breaker_transition(
            self.cfg,
            layer_id=layer_id,
            arm_id=arm_id,
            tripped=False,
            noshow_rate=0.0,
            sample_count=0,
            reason="MANUAL_RECOVERY_RESET",
        )
        snap = self.registry.snapshot()
        return BreakerEvalOutcome(
            state=state,
            action_taken="RESET_TO_ACTIVE",
            fallback_target_arm=arm_id if any(a.arm_id == arm_id for a in layer.arms) else layer.baseline_arm().arm_id,
            new_global_config_hash=snap.global_config_hash,
        )

    def active_trips(self) -> list[TrippedArmState]:
        return load_active_trips(self.cfg)

    def all_states(self) -> list[TrippedArmState]:
        return load_all_breaker_states(self.cfg)
