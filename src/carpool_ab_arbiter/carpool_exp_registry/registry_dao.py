from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from typing import Any

from carpool_ab_arbiter.core import (
    AllocationBudgetError,
    ArbiterStoreConfig,
    ArbiterStoreError,
    BucketBoundaryError,
    RegistryConflictError,
    run_read_query,
    run_write_tx,
)
from .contracts import ArmBucketSpec, ExperimentLayerSpec

TOTAL_BPS = 10000


def validate_layer_arms_strict(arms_raw: list[dict[str, Any]]) -> list[ArmBucketSpec]:
    """Enforce half-open [low_bps, high_bps) contiguity and exact 10000 bps sum."""
    if not arms_raw:
        raise AllocationBudgetError("Layer must define at least one arm totaling 10000 bps")

    parsed: list[ArmBucketSpec] = []
    seen_ids: set[str] = set()
    for raw in arms_raw:
        arm_id = str(raw["arm_id"]).strip()
        if not arm_id or arm_id in seen_ids:
            raise BucketBoundaryError(f"Invalid or duplicate arm_id: {arm_id!r}")
        seen_ids.add(arm_id)
        low = int(raw["low_bps"])
        high = int(raw["high_bps"])
        if low < 0 or high > TOTAL_BPS or low >= high:
            raise BucketBoundaryError(
                f"Invalid half-open range [{low}, {high}) for arm {arm_id}"
            )
        parsed.append(
            ArmBucketSpec(
                arm_id=arm_id,
                low_bps=low,
                high_bps=high,
                is_baseline=bool(raw.get("is_baseline", False)),
                logit_bias=float(raw.get("logit_bias", 0.0)),
            )
        )

    ordered = sorted(parsed, key=lambda a: (a.low_bps, a.high_bps, a.arm_id))
    total_width = sum(a.width_bps for a in ordered)
    if total_width != TOTAL_BPS:
        raise AllocationBudgetError(
            f"Layer arm widths sum to {total_width} bps, expected exact {TOTAL_BPS} bps"
        )

    cursor = 0
    for arm in ordered:
        if arm.low_bps < cursor:
            raise BucketBoundaryError(
                f"Bucket overlap on {arm.arm_id}: starts at {arm.low_bps} before previous high {cursor}"
            )
        if arm.low_bps > cursor:
            raise BucketBoundaryError(
                f"Bucket gap before {arm.arm_id}: starts at {arm.low_bps}, expected {cursor}"
            )
        cursor = arm.high_bps

    if cursor != TOTAL_BPS:
        raise AllocationBudgetError(f"Layer coverage ends at {cursor} bps, expected {TOTAL_BPS}")
    return ordered


def compute_layer_hash(layer_id: str, layer_order: int, salt: str, revision: int, arms: list[ArmBucketSpec]) -> str:
    canonical = {
        "layer_id": layer_id,
        "layer_order": layer_order,
        "salt": salt,
        "revision": revision,
        "arms": [a.to_dict() for a in arms],
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def compute_global_registry_hash(layers: list[ExperimentLayerSpec], tripped_keys: list[str] | None = None) -> str:
    canonical = {
        "layers": [{"layer_id": ly.layer_id, "revision": ly.revision, "config_hash": ly.config_hash} for ly in sorted(layers, key=lambda x: (x.layer_order, x.layer_id))],
        "tripped": sorted(tripped_keys or []),
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def row_to_layer(row: dict[str, Any]) -> ExperimentLayerSpec:
    payload = json.loads(row["layer_json"])
    arms = [
        ArmBucketSpec(
            arm_id=str(a["arm_id"]),
            low_bps=int(a["low_bps"]),
            high_bps=int(a["high_bps"]),
            is_baseline=bool(a.get("is_baseline", False)),
            logit_bias=float(a.get("logit_bias", 0.0)),
        )
        for a in payload["arms"]
    ]
    return ExperimentLayerSpec(
        layer_id=str(row["layer_id"]),
        layer_order=int(row["layer_order"]),
        salt=str(payload["salt"]),
        revision=int(row["revision"]),
        config_hash=str(row["config_hash"]),
        arms=arms,
        updated_ms=int(row["updated_ms"]),
    )


def persist_layer_spec(
    cfg: ArbiterStoreConfig,
    layer_payload: dict[str, Any],
    expected_revision: int | None = None,
) -> ExperimentLayerSpec:
    layer_id = str(layer_payload["layer_id"]).strip()
    layer_order = int(layer_payload.get("layer_order", 1))
    salt = str(layer_payload.get("salt") or f"salt_{layer_id}")
    arms = validate_layer_arms_strict(list(layer_payload.get("arms") or []))
    now_ms = int(time.time() * 1000)

    def _tx(conn: sqlite3.Connection) -> ExperimentLayerSpec:
        cur = conn.execute(
            "SELECT revision FROM exp_layer_configs WHERE layer_id = ?",
            (layer_id,),
        ).fetchone()
        current_rev = int(cur["revision"]) if cur is not None else 0
        if expected_revision is not None and current_rev != expected_revision:
            raise RegistryConflictError(
                f"Revision mismatch for {layer_id}: expected {expected_revision}, actual {current_rev}"
            )
        next_rev = current_rev + 1
        cfg_hash = compute_layer_hash(layer_id, layer_order, salt, next_rev, arms)
        layer_json = json.dumps(
            {
                "layer_id": layer_id,
                "layer_order": layer_order,
                "salt": salt,
                "arms": [a.to_dict() for a in arms],
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        if cur is None:
            conn.execute(
                """
                INSERT INTO exp_layer_configs (
                    layer_id, layer_order, revision, config_hash, layer_json, updated_ms
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (layer_id, layer_order, next_rev, cfg_hash, layer_json, now_ms),
            )
        else:
            conn.execute(
                """
                UPDATE exp_layer_configs
                SET layer_order = ?, revision = ?, config_hash = ?, layer_json = ?, updated_ms = ?
                WHERE layer_id = ?
                """,
                (layer_order, next_rev, cfg_hash, layer_json, now_ms, layer_id),
            )
        saved = conn.execute("SELECT * FROM exp_layer_configs WHERE layer_id = ?", (layer_id,)).fetchone()
        if saved is None:
            raise ArbiterStoreError(f"Failed to load persisted layer {layer_id}")
        return row_to_layer(dict(saved))

    return run_write_tx(cfg, _tx)


def fetch_all_layers(cfg: ArbiterStoreConfig) -> list[ExperimentLayerSpec]:
    rows = run_read_query(cfg, "SELECT * FROM exp_layer_configs ORDER BY layer_order ASC, layer_id ASC")
    return [row_to_layer(r) for r in rows]
