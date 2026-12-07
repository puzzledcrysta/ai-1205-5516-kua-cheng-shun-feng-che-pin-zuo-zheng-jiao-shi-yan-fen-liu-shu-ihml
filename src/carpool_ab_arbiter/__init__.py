from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from carpool_ab_arbiter.carpool_ab_ledger import CarpoolAbLedgerService
from carpool_ab_arbiter.carpool_exp_registry import CarpoolExpRegistryService
from carpool_ab_arbiter.carpool_srm_detector import CarpoolSrmDetectorService
from carpool_ab_arbiter.core import load_ab_defaults
from carpool_ab_arbiter.fare_cuped_estimator import FareCupedEstimatorService
from carpool_ab_arbiter.noshow_guard_breaker import NoshowGuardBreakerService
from carpool_ab_arbiter.ride_layer_router import RideLayerRouterService
from carpool_ab_arbiter.seat_bucket_assigner import SeatBucketAssignerService


class CarpoolAbEngine:
    """Coordinating engine for carpool orthogonal A/B routing, SRM, CUPED, and no-show circuit breaking."""

    def __init__(self, db_path: str | Path, cfg_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.settings = load_ab_defaults(cfg_path)
        self.registry = CarpoolExpRegistryService(self.db_path)
        self.registry.ensure_initialized()
        self.breaker = NoshowGuardBreakerService(
            db_path=self.db_path,
            registry=self.registry,
            noshow_threshold=float(self.settings.get("noshow_trip_threshold", 0.12)),
            min_samples=int(self.settings.get("noshow_min_samples", 20)),
        )
        self.router = RideLayerRouterService()
        self.assigner = SeatBucketAssignerService()
        self.srm = CarpoolSrmDetectorService(
            chi2_critical=float(self.settings.get("srm_chi2_critical", 10.8276)),
        )
        self.cuped = FareCupedEstimatorService(
            cuped_eps=float(self.settings.get("cuped_eps", 1e-9)),
        )
        self.ledger = CarpoolAbLedgerService(self.db_path)

    def sync_caches(self, global_config_hash: str) -> dict[str, bool]:
        """Propagate global_config_hash updates across router & bucket assigner caches."""
        return {
            "ride_layer_router": self.router.invalidate_on_config_hash(global_config_hash),
            "seat_bucket_assigner": self.assigner.invalidate_on_config_hash(global_config_hash),
        }

    def publish_layer_config(
        self,
        layer_payload: dict[str, Any],
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        snap = self.registry.publish_layer(layer_payload, expected_revision=expected_revision)
        invalidations = self.sync_caches(snap.global_config_hash)
        return {
            "registry": snap.to_dict(),
            "cache_invalidations": invalidations,
        }

    def assign_ride_request(self, request_payload: dict[str, Any]) -> dict[str, Any]:
        req_id = str(request_payload.get("request_id") or "ride_anon")
        pax_id = str(request_payload.get("passenger_id") or "pax_anon")
        corridor = str(request_payload.get("corridor") or "BJ-TJ")
        overrides = list(request_payload.get("overrides") or [])

        snap = self.registry.snapshot()
        tripped = self.breaker.active_trips()
        route_plan = self.router.build_route_plan(
            request_id=req_id,
            snapshot=snap,
            raw_overrides=overrides,
            tripped_states=tripped,
        )
        decision = self.assigner.assign_ride(
            request_id=req_id,
            passenger_id=pax_id,
            corridor=corridor,
            snapshot=snap,
            route_plan=route_plan,
        )
        ledger_entry = self.ledger.record_decision(decision)
        return {
            "route_plan": route_plan.to_dict(),
            "decision": decision.to_dict(),
            "ledger_entry": ledger_entry.to_dict(),
        }

    def evaluate_noshow_breaker(self, telemetry: dict[str, Any]) -> dict[str, Any]:
        outcome = self.breaker.evaluate_arm(
            layer_id=str(telemetry["layer_id"]),
            arm_id=str(telemetry["arm_id"]),
            completed_rides=int(telemetry["completed_rides"]),
            noshow_rides=int(telemetry["noshow_rides"]),
            reason=str(telemetry.get("reason") or "noshow_guardrail"),
        )
        invalidations = self.sync_caches(outcome.new_global_config_hash)
        res = outcome.to_dict()
        res["cache_invalidations"] = invalidations
        return res

    def evaluate_srm(
        self,
        layer_id: str,
        observed_counts: dict[str, int],
        use_logit_weights: bool = False,
    ) -> dict[str, Any]:
        layer = self.registry.get_layer(layer_id)
        return self.srm.check_srm(layer, observed_counts, use_logit_weights=use_logit_weights).to_dict()

    def estimate_cuped(
        self,
        observations: list[dict[str, Any]],
        control_arm: str,
        treatment_arm: str,
        assign_ts: int,
    ) -> dict[str, Any]:
        return self.cuped.estimate_lift(
            observations=observations,
            control_arm=control_arm,
            treatment_arm=treatment_arm,
            assign_ts=assign_ts,
        ).to_dict()


def load_ab_fixture(filename: str) -> Any:
    root = Path(__file__).resolve().parents[2]
    return json.loads((root / "sample_data" / filename).read_text(encoding="utf-8"))


def create_engine(db_path: str | Path | None = None) -> CarpoolAbEngine:
    resolved = Path(db_path or os.environ.get("CARPOOL_AB_DB") or "./carpool_arbiter.db")
    return CarpoolAbEngine(resolved)


__all__ = [
    "CarpoolAbEngine",
    "create_engine",
    "load_ab_fixture",
]
