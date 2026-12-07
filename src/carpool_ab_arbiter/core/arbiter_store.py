from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, TypeVar

T = TypeVar("T")


class ArbiterStoreError(RuntimeError):
    """Base error for carpool experiment registry and ledger storage."""


class BucketBoundaryError(ArbiterStoreError):
    """Raised when experiment arm bucket ranges overlap, leave gaps, or invert."""


class AllocationBudgetError(ArbiterStoreError):
    """Raised when layer bucket allocations do not sum to exact 10000 bps."""


class RegistryConflictError(ArbiterStoreError):
    """Raised on optimistic revision conflict during layer config mutation."""


@dataclass(frozen=True)
class ArbiterStoreConfig:
    db_path: Path

    @classmethod
    def from_path(cls, raw_path: str | Path) -> "ArbiterStoreConfig":
        p = Path(raw_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        return cls(db_path=p)


_TABLES = (
    """
    CREATE TABLE IF NOT EXISTS exp_layer_configs (
        layer_id TEXT PRIMARY KEY,
        layer_order INTEGER NOT NULL,
        revision INTEGER NOT NULL,
        config_hash TEXT NOT NULL,
        layer_json TEXT NOT NULL,
        updated_ms INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS breaker_trip_log (
        trip_key TEXT PRIMARY KEY,
        layer_id TEXT NOT NULL,
        arm_id TEXT NOT NULL,
        tripped INTEGER NOT NULL,
        noshow_rate REAL NOT NULL,
        sample_count INTEGER NOT NULL,
        reason TEXT NOT NULL,
        config_hash TEXT NOT NULL,
        tripped_ms INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ab_decision_ledger (
        ledger_seq INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id TEXT NOT NULL,
        passenger_id TEXT NOT NULL,
        corridor TEXT NOT NULL,
        config_hash TEXT NOT NULL,
        cache_epoch INTEGER NOT NULL,
        assignments_json TEXT NOT NULL,
        created_ms INTEGER NOT NULL,
        decision_status TEXT NOT NULL DEFAULT 'CONFIRMED',
        computed_ms INTEGER NOT NULL DEFAULT 0,
        adjudication TEXT NOT NULL DEFAULT ''
    )
    """,
)

# Columns added after the initial ledger schema.  Existing databases are
# migrated in-place so an old WAL file keeps working after an upgrade.
_LEDGER_MIGRATED_COLUMNS: tuple[tuple[str, str], ...] = (
    ("decision_status", "TEXT NOT NULL DEFAULT 'CONFIRMED'"),
    ("computed_ms", "INTEGER NOT NULL DEFAULT 0"),
    ("adjudication", "TEXT NOT NULL DEFAULT ''"),
)

_LEDGER_DECISION_INDEX = "idx_ab_decision_request_config"
_LEDGER_REQUEST_INDEX = "idx_ab_decision_request"


def _migrate_ledger_schema(conn: sqlite3.Connection) -> None:
    """Add post-release ledger columns and indexes without touching existing rows."""
    existing = {str(row[1]) for row in conn.execute("PRAGMA table_info(ab_decision_ledger)")}
    for column, ddl in _LEDGER_MIGRATED_COLUMNS:
        if column not in existing:
            conn.execute(f"ALTER TABLE ab_decision_ledger ADD COLUMN {column} {ddl}")
    try:
        conn.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS {_LEDGER_DECISION_INDEX} "
            "ON ab_decision_ledger (request_id, config_hash)"
        )
    except sqlite3.IntegrityError:
        # A legacy database may already hold duplicate (request, config) rows;
        # keep operating with a non-unique index rather than failing to open.
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS {_LEDGER_DECISION_INDEX} "
            "ON ab_decision_ledger (request_id, config_hash)"
        )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS {_LEDGER_REQUEST_INDEX} "
        "ON ab_decision_ledger (request_id, ledger_seq)"
    )


def _open_conn(cfg: ArbiterStoreConfig) -> sqlite3.Connection:
    conn = sqlite3.connect(str(cfg.db_path), timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    for ddl in _TABLES:
        conn.execute(ddl)
    _migrate_ledger_schema(conn)
    return conn


def run_read_query(cfg: ArbiterStoreConfig, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    conn = _open_conn(cfg)
    try:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def run_write_tx(cfg: ArbiterStoreConfig, worker: Callable[[sqlite3.Connection], T]) -> T:
    conn = _open_conn(cfg)
    try:
        conn.execute("BEGIN IMMEDIATE")
        outcome = worker(conn)
        conn.execute("COMMIT")
        return outcome
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def save_json_atomic(path: str | Path, content: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(content, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp_file = tempfile.mkstemp(prefix=".ab_", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_file, target)
    except Exception:
        if os.path.exists(tmp_file):
            os.unlink(tmp_file)
        raise
    return target


def load_ab_defaults(cfg_path: str | Path | None = None) -> dict[str, Any]:
    candidates: list[Path] = []
    if cfg_path is not None:
        candidates.append(Path(cfg_path))
    env_val = os.environ.get("CARPOOL_AB_CFG")
    if env_val:
        candidates.append(Path(env_val))
    candidates.append(Path(__file__).resolve().parents[3] / "configs" / "carpool_ab_defaults.json")
    for cand in candidates:
        if cand.is_file():
            return json.loads(cand.read_text(encoding="utf-8"))
    return {
        "service": "carpool_ab_arbiter",
        "total_bps_capacity": 10000,
        "srm_chi2_critical": 10.8276,
        "noshow_trip_threshold": 0.12,
        "noshow_min_samples": 20,
        "cuped_eps": 1e-9,
    }
