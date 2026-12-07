from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from carpool_ab_arbiter.core import ArbiterStoreConfig, run_read_query, run_write_tx, save_json_atomic
from carpool_ab_arbiter.seat_bucket_assigner.contracts import RideBucketDecision
from .contracts import AbLedgerEntry, AbLedgerSummary


def append_ab_decision(cfg: ArbiterStoreConfig, decision: RideBucketDecision) -> AbLedgerEntry:
    now_ms = int(time.time() * 1000)
    assignments_list = [a.to_dict() for a in decision.assignments]
    assignments_json = json.dumps(assignments_list, ensure_ascii=False, sort_keys=True)

    def _tx(conn: sqlite3.Connection) -> int:
        cur = conn.execute(
            """
            INSERT INTO ab_decision_ledger (
                request_id, passenger_id, corridor, config_hash,
                cache_epoch, assignments_json, created_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                decision.request_id,
                decision.passenger_id,
                decision.corridor,
                decision.global_config_hash,
                decision.cache_epoch,
                assignments_json,
                now_ms,
            ),
        )
        return int(cur.lastrowid or 0)

    seq_id = run_write_tx(cfg, _tx)
    return AbLedgerEntry(
        ledger_seq=seq_id,
        request_id=decision.request_id,
        passenger_id=decision.passenger_id,
        corridor=decision.corridor,
        config_hash=decision.global_config_hash,
        cache_epoch=decision.cache_epoch,
        assignments=assignments_list,
        created_ms=now_ms,
    )


def query_ab_ledger(cfg: ArbiterStoreConfig, limit: int = 50, corridor: str | None = None) -> list[AbLedgerEntry]:
    if corridor:
        rows = run_read_query(
            cfg,
            "SELECT * FROM ab_decision_ledger WHERE corridor = ? ORDER BY ledger_seq DESC LIMIT ?",
            (corridor, max(1, int(limit))),
        )
    else:
        rows = run_read_query(
            cfg,
            "SELECT * FROM ab_decision_ledger ORDER BY ledger_seq DESC LIMIT ?",
            (max(1, int(limit)),),
        )
    entries: list[AbLedgerEntry] = []
    for row in rows:
        entries.append(
            AbLedgerEntry(
                ledger_seq=int(row["ledger_seq"]),
                request_id=str(row["request_id"]),
                passenger_id=str(row["passenger_id"]),
                corridor=str(row["corridor"]),
                config_hash=str(row["config_hash"]),
                cache_epoch=int(row["cache_epoch"]),
                assignments=list(json.loads(row["assignments_json"])),
                created_ms=int(row["created_ms"]),
            )
        )
    return entries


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
