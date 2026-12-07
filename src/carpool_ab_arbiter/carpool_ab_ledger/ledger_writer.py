from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from carpool_ab_arbiter.carpool_exp_registry.registry_dao import (
    compute_global_registry_hash,
    row_to_layer,
)
from carpool_ab_arbiter.core import ArbiterStoreConfig, run_read_query, run_write_tx, save_json_atomic
from carpool_ab_arbiter.seat_bucket_assigner.contracts import RideBucketDecision
from .contracts import AbLedgerEntry, AbLedgerSummary

STATUS_CONFIRMED = "CONFIRMED"
STATUS_ADJUDICATED_TO_BASELINE = "ADJUDICATED_TO_BASELINE"
STATUS_ADJUDICATED_ORIGINAL_UPHELD = "ADJUDICATED_ORIGINAL_UPHELD"


def _row_to_entry(row: dict[str, Any]) -> AbLedgerEntry:
    return AbLedgerEntry(
        ledger_seq=int(row["ledger_seq"]),
        request_id=str(row["request_id"]),
        passenger_id=str(row["passenger_id"]),
        corridor=str(row["corridor"]),
        config_hash=str(row["config_hash"]),
        cache_epoch=int(row["cache_epoch"]),
        assignments=list(json.loads(row["assignments_json"])),
        created_ms=int(row["created_ms"]),
        decision_status=str(row.get("decision_status") or STATUS_CONFIRMED),
        computed_ms=int(row.get("computed_ms") or 0),
        adjudication=str(row.get("adjudication") or ""),
    )


def _select_request_config(
    conn: sqlite3.Connection,
    request_id: str,
    config_hash: str,
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM ab_decision_ledger WHERE request_id = ? AND config_hash = ? "
        "ORDER BY ledger_seq ASC LIMIT 1",
        (request_id, config_hash),
    ).fetchone()
    return dict(row) if row is not None else None


def _load_current_trip_race(conn: sqlite3.Connection) -> tuple[str, dict[tuple[str, str], str], dict[str, str]]:
    """Read current registry hash, tripped (layer, arm) pairs, and baseline arms in one snapshot."""
    layer_rows = conn.execute(
        "SELECT * FROM exp_layer_configs ORDER BY layer_order ASC, layer_id ASC"
    ).fetchall()
    layers = [row_to_layer(dict(r)) for r in layer_rows]
    trip_rows = conn.execute(
        "SELECT trip_key, layer_id, arm_id FROM breaker_trip_log WHERE tripped = 1"
    ).fetchall()
    tripped_keys = sorted(str(r["trip_key"]) for r in trip_rows)
    tripped_pairs = {(str(r["layer_id"]), str(r["arm_id"])): str(r["trip_key"]) for r in trip_rows}
    baseline_map = {ly.layer_id: ly.baseline_arm().arm_id for ly in layers}
    current_hash = compute_global_registry_hash(layers, tripped_keys=tripped_keys)
    return current_hash, tripped_pairs, baseline_map


def _adjudicate_against_trip_race(
    decision: RideBucketDecision,
    assignments: list[dict[str, Any]],
    current_hash: str,
    tripped_pairs: dict[tuple[str, str], str],
    baseline_map: dict[str, str],
) -> tuple[list[dict[str, Any]], str, str, str]:
    """Decide at commit time whether a computed-but-uncommitted decision may stand.

    A decision that selected an arm which became tripped before the ledger write
    can no longer be served; it is re-anchored to that layer's baseline and
    recorded as a breaker fallback.  A decision not touching any tripped arm is
    upheld even if the global config hash moved meanwhile.
    """
    stale = [
        (idx, a)
        for idx, a in enumerate(assignments)
        if (str(a.get("layer_id")), str(a.get("selected_arm"))) in tripped_pairs
    ]
    if stale:
        rewritten = [dict(a) for a in assignments]
        touched: list[str] = []
        for idx, assignment in stale:
            layer_id = str(assignment.get("layer_id"))
            original_arm = str(assignment.get("selected_arm"))
            touched.append(f"{layer_id}:{original_arm}")
            rewritten[idx]["selected_arm"] = baseline_map.get(layer_id, original_arm)
            rewritten[idx]["assignment_mode"] = "BREAKER_TRIPPED_TO_BASELINE"
            rewritten[idx]["was_tripped_fallback"] = True
            rewritten[idx]["winning_rule_id"] = (
                f"breaker_adjudication:{assignment.get('winning_rule_id') or 'HASH_BUCKET_DEFAULT'}"
            )
        adjudication = "BREAKER_TRIP_RACE_AT_COMMIT:" + ",".join(sorted(touched))
        return rewritten, current_hash, STATUS_ADJUDICATED_TO_BASELINE, adjudication

    if current_hash != decision.global_config_hash:
        return (
            assignments,
            decision.global_config_hash,
            STATUS_ADJUDICATED_ORIGINAL_UPHELD,
            "CONFIG_CHANGED_NO_TRIPPED_ARM_TOUCHED",
        )

    return assignments, decision.global_config_hash, STATUS_CONFIRMED, ""


def append_ab_decision(
    cfg: ArbiterStoreConfig,
    decision: RideBucketDecision,
) -> tuple[AbLedgerEntry, bool]:
    """Persist one exposure decision exactly once per (order, config version).

    Returns ``(entry, created)``.  ``created`` is False when the same order under
    the same config version already has an exposure (concurrent retry or replayed
    read), in which case the stored entry wins and no extra exposure is counted.
    A later config version for the same order is a fresh exposure record.
    """
    now_ms = int(time.time() * 1000)
    computed_ms = int(decision.computed_ms or now_ms)

    def _tx(conn: sqlite3.Connection) -> tuple[AbLedgerEntry, bool]:
        if decision.replayed:
            # Re-serving a confirmed decision returns its immutable exposure
            # record verbatim; it is never re-adjudicated against later breaker
            # state and never creates a duplicate exposure.
            existing_replay = _select_request_config(
                conn, decision.request_id, decision.global_config_hash
            )
            if existing_replay is not None:
                return _row_to_entry(existing_replay), False

        current_hash, tripped_pairs, baseline_map = _load_current_trip_race(conn)
        assignments_list, final_hash, status, adjudication = _adjudicate_against_trip_race(
            decision,
            [a.to_dict() for a in decision.assignments],
            current_hash,
            tripped_pairs,
            baseline_map,
        )

        existing = _select_request_config(conn, decision.request_id, final_hash)
        if existing is not None:
            return _row_to_entry(existing), False

        assignments_json = json.dumps(assignments_list, ensure_ascii=False, sort_keys=True)
        cur = conn.execute(
            """
            INSERT INTO ab_decision_ledger (
                request_id, passenger_id, corridor, config_hash,
                cache_epoch, assignments_json, created_ms,
                decision_status, computed_ms, adjudication
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                decision.request_id,
                decision.passenger_id,
                decision.corridor,
                final_hash,
                decision.cache_epoch,
                assignments_json,
                now_ms,
                status,
                computed_ms,
                adjudication,
            ),
        )
        return (
            AbLedgerEntry(
                ledger_seq=int(cur.lastrowid or 0),
                request_id=decision.request_id,
                passenger_id=decision.passenger_id,
                corridor=decision.corridor,
                config_hash=final_hash,
                cache_epoch=decision.cache_epoch,
                assignments=assignments_list,
                created_ms=now_ms,
                decision_status=status,
                computed_ms=computed_ms,
                adjudication=adjudication,
            ),
            True,
        )

    return run_write_tx(cfg, _tx)


def find_entry(
    cfg: ArbiterStoreConfig,
    request_id: str,
    config_hash: str | None = None,
) -> AbLedgerEntry | None:
    """Look up the persisted exposure decision for a single order."""
    if config_hash is not None:
        rows = run_read_query(
            cfg,
            "SELECT * FROM ab_decision_ledger WHERE request_id = ? AND config_hash = ? "
            "ORDER BY ledger_seq DESC LIMIT 1",
            (request_id, config_hash),
        )
    else:
        rows = run_read_query(
            cfg,
            "SELECT * FROM ab_decision_ledger WHERE request_id = ? "
            "ORDER BY ledger_seq DESC LIMIT 1",
            (request_id,),
        )
    return _row_to_entry(rows[0]) if rows else None


def query_ab_ledger(
    cfg: ArbiterStoreConfig,
    limit: int = 50,
    corridor: str | None = None,
    request_id: str | None = None,
) -> list[AbLedgerEntry]:
    clauses: list[str] = []
    params: list[Any] = []
    if corridor:
        clauses.append("corridor = ?")
        params.append(corridor)
    if request_id:
        clauses.append("request_id = ?")
        params.append(request_id)
    where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
    rows = run_read_query(
        cfg,
        f"SELECT * FROM ab_decision_ledger {where}ORDER BY ledger_seq DESC LIMIT ?",
        (*params, max(1, int(limit))),
    )
    return [_row_to_entry(r) for r in rows]


def count_corridor_exposures(cfg: ArbiterStoreConfig) -> dict[str, int]:
    rows = run_read_query(
        cfg,
        "SELECT corridor, COUNT(*) AS cnt FROM ab_decision_ledger GROUP BY corridor ORDER BY corridor ASC",
    )
    return {str(r["corridor"]): int(r["cnt"]) for r in rows}


def summarize_ab_ledger(entries: list[AbLedgerEntry]) -> AbLedgerSummary:
    tripped_fb = 0
    hashes: list[str] = []
    seen_hashes: set[str] = set()
    arm_counts: dict[str, int] = {}

    for entry in entries:
        if entry.config_hash not in seen_hashes:
            seen_hashes.add(entry.config_hash)
            hashes.append(entry.config_hash)
        for assign in entry.assignments:
            if assign.get("was_tripped_fallback"):
                tripped_fb += 1
            arm_key = f"{assign.get('layer_id')}:{assign.get('selected_arm')}"
            arm_counts[arm_key] = arm_counts.get(arm_key, 0) + 1

    return AbLedgerSummary(
        total_decisions=len(entries),
        tripped_fallbacks=tripped_fb,
        distinct_config_hashes=hashes,
        arm_exposure_counts=arm_counts,
    )


def export_ab_ledger_snapshot(
    cfg: ArbiterStoreConfig,
    dest_path: str | Path,
    limit: int = 100,
) -> dict[str, Any]:
    entries = query_ab_ledger(cfg, limit=limit)
    summary = summarize_ab_ledger(entries)
    payload = {
        "summary": summary.to_dict(),
        "entries": [e.to_dict() for e in entries],
    }
    save_json_atomic(dest_path, payload)
    return payload
