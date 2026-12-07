from __future__ import annotations

from pathlib import Path
from typing import Any

from carpool_ab_arbiter.core import ArbiterStoreConfig, ArbiterStoreError, run_read_query
from .contracts import ExperimentLayerSpec, RegistrySnapshot
from .registry_dao import (
    compute_global_registry_hash,
    fetch_all_layers,
    persist_layer_spec,
)

DEFAULT_LAYERS: tuple[dict[str, Any], ...] = (
    {
        "layer_id": "layer_seat_pricing",
        "layer_order": 1,
        "salt": "salt_seat_pricing_2026",
        "arms": [
            {"arm_id": "control_base", "low_bps": 0, "high_bps": 5000, "is_baseline": True, "logit_bias": 0.0},
            {"arm_id": "treat_dynamic_split", "low_bps": 5000, "high_bps": 8000, "is_baseline": False, "logit_bias": 0.15},
            {"arm_id": "treat_early_bird", "low_bps": 8000, "high_bps": 10000, "is_baseline": False, "logit_bias": -0.05},
        ],
    },
    {
        "layer_id": "layer_detour_match",
        "layer_order": 2,
        "salt": "salt_detour_match_2026",
        "arms": [
            {"arm_id": "detour_control", "low_bps": 0, "high_bps": 6000, "is_baseline": True, "logit_bias": 0.0},
            {"arm_id": "detour_tight_radius", "low_bps": 6000, "high_bps": 10000, "is_baseline": False, "logit_bias": 0.10},
        ],
    },
)


class CarpoolExpRegistryService:
    """SQLite WAL registry managing orthogonal carpool experiment layers and exact 10000 bps budgets."""

    def __init__(self, db_path: str | Path) -> None:
        self.cfg = ArbiterStoreConfig.from_path(db_path)

    def ensure_initialized(self, seed_layers: list[dict[str, Any]] | None = None) -> RegistrySnapshot:
        existing = fetch_all_layers(self.cfg)
        if not existing:
            for item in (seed_layers if seed_layers is not None else list(DEFAULT_LAYERS)):
                persist_layer_spec(self.cfg, item, expected_revision=0)
        return self.snapshot()

    def publish_layer(
        self,
        layer_payload: dict[str, Any],
        expected_revision: int | None = None,
    ) -> RegistrySnapshot:
        persist_layer_spec(self.cfg, layer_payload, expected_revision=expected_revision)
        return self.snapshot()

    def get_layer(self, layer_id: str) -> ExperimentLayerSpec:
        for ly in fetch_all_layers(self.cfg):
            if ly.layer_id == layer_id:
                return ly
        raise ArbiterStoreError(f"Unknown experiment layer: {layer_id}")

    def snapshot(self) -> RegistrySnapshot:
        layers = fetch_all_layers(self.cfg)
        trip_rows = run_read_query(
            self.cfg,
            "SELECT trip_key FROM breaker_trip_log WHERE tripped = 1 ORDER BY trip_key ASC",
        )
        tripped_keys = [str(r["trip_key"]) for r in trip_rows]
        global_hash = compute_global_registry_hash(layers, tripped_keys=tripped_keys)
        return RegistrySnapshot(global_config_hash=global_hash, layers=layers)
