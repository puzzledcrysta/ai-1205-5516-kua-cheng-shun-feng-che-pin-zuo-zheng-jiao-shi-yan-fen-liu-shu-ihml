from __future__ import annotations

import hashlib
import sqlite3
import time
from typing import Any

from carpool_ab_arbiter.core import ArbiterStoreConfig, run_read_query, run_write_tx
from .contracts import TrippedArmState


def make_trip_key(layer_id: str, arm_id: str) -> str:
    return f"{layer_id}::{arm_id}"


def compute_noshow_rate(noshow_rides: int, completed_rides: int) -> tuple[float, bool]:
    """Compute bounded no-show ratio guarding zero completed rides."""
    if completed_rides <= 0:
        return 0.0, True
    rate = max(0.0, min(1.0, float(noshow_rides) / float(completed_rides)))
    return rate, False


def record_breaker_transition(
    cfg: ArbiterStoreConfig,
    layer_id: str,
    arm_id: str,
    tripped: bool,
    noshow_rate: float,
    sample_count: int,
    reason: str,
) -> TrippedArmState:
    trip_key = make_trip_key(layer_id, arm_id)
    now_ms = int(time.time() * 1000)
    trip_hash = hashlib.sha256(
        f"{trip_key}:{int(tripped)}:{round(noshow_rate, 6)}:{reason}".encode("utf-8")
    ).hexdigest()

    def _tx(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            INSERT OR REPLACE INTO breaker_trip_log (
                trip_key, layer_id, arm_id, tripped, noshow_rate,
                sample_count, reason, config_hash, tripped_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trip_key,
                layer_id,
                arm_id,
                1 if tripped else 0,
                float(noshow_rate),
                int(sample_count),
                reason,
                trip_hash,
                now_ms,
            ),
        )

    run_write_tx(cfg, _tx)
    return TrippedArmState(
        trip_key=trip_key,
        layer_id=layer_id,
        arm_id=arm_id,
        tripped=tripped,
        noshow_rate=round(float(noshow_rate), 6),
        sample_count=int(sample_count),
        reason=reason,
        config_hash=trip_hash,
        tripped_ms=now_ms,
    )


def load_active_trips(cfg: ArbiterStoreConfig) -> list[TrippedArmState]:
    rows = run_read_query(
        cfg,
        "SELECT * FROM breaker_trip_log WHERE tripped = 1 ORDER BY trip_key ASC",
    )
    return [_row_to_trip_state(r) for r in rows]


def load_all_breaker_states(cfg: ArbiterStoreConfig) -> list[TrippedArmState]:
    rows = run_read_query(cfg, "SELECT * FROM breaker_trip_log ORDER BY tripped_ms DESC")
    return [_row_to_trip_state(r) for r in rows]


def _row_to_trip_state(row: dict[str, Any]) -> TrippedArmState:
    return TrippedArmState(
        trip_key=str(row["trip_key"]),
        layer_id=str(row["layer_id"]),
        arm_id=str(row["arm_id"]),
        tripped=bool(row["tripped"]),
        noshow_rate=float(row["noshow_rate"]),
        sample_count=int(row["sample_count"]),
        reason=str(row["reason"]),
        config_hash=str(row["config_hash"]),
        tripped_ms=int(row["tripped_ms"]),
    )
