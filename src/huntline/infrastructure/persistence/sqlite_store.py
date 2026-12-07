"""Local SQLite store for huntline-oss (sources, opportunities, watches, deliveries)."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from huntline.domain.entities import (
    OpportunityDomain,
    RawOpportunity,
    SearchCriteria,
    WatchDelivery,
    WatchRecord,
)
from huntline.domain.pipeline import canonical_opportunity_hash

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    config_json TEXT NOT NULL,
    rate_limit INTEGER NOT NULL,
    last_sync_at TEXT
);

CREATE TABLE IF NOT EXISTS opportunities (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    canonical_hash TEXT NOT NULL UNIQUE,
    domain TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    source_url TEXT NOT NULL,
    verified_at TEXT,
    expires_at TEXT
);

CREATE TABLE IF NOT EXISTS watches (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    criteria_json TEXT NOT NULL,
    min_score INTEGER NOT NULL,
    schedule TEXT NOT NULL,
    callback_url TEXT NOT NULL,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deliveries (
    id TEXT PRIMARY KEY,
    watch_id TEXT NOT NULL,
    opportunity_id TEXT NOT NULL,
    fit_score INTEGER NOT NULL,
    sent_at TEXT NOT NULL,
    task_id TEXT NOT NULL,
    UNIQUE(watch_id, opportunity_id)
);
"""


class HuntlineStore:
    """Thread-safe local SQLite store implementing HuntlineRepository."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path = str(db_path)
        self._lock = threading.RLock()
        self._scheduler_lock = threading.Lock()
        self._conn = sqlite3.connect(
            self._db_path,
            isolation_level=None,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            if self._db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(_SCHEMA_SQL)

    @contextmanager
    def scheduler_lease(self, lock_name: str = "huntline:watch_scheduler") -> Iterator[bool]:
        """Acquire a non-blocking local scheduler lease so overlapping ticks skip cleanly."""
        _ = lock_name
        acquired = self._scheduler_lock.acquire(blocking=False)
        try:
            yield acquired
        finally:
            if acquired:
                self._scheduler_lock.release()

    def upsert_source(
        self,
        *,
        source_id: str,
        name: str,
        source_type: str,
        config: dict[str, object] | None = None,
        rate_limit: int = 60,
        last_sync_at: datetime | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO sources (id, name, type, config_json, rate_limit, last_sync_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    type = excluded.type,
                    last_sync_at = excluded.last_sync_at
                """,
                (
                    source_id,
                    name,
                    source_type,
                    json.dumps(config or {}),
                    rate_limit,
                    last_sync_at.isoformat() if last_sync_at else None,
                ),
            )

    def upsert_opportunity(self, item: RawOpportunity) -> tuple[RawOpportunity, bool]:
        c_hash = canonical_opportunity_hash(item.source_url, item.entity, item.published_at)
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM opportunities WHERE canonical_hash = ?", (c_hash,)
            ).fetchone()
            if existing is not None:
                stored = item.model_copy(update={"id": existing["id"]})
                self._conn.execute(
                    """
                    UPDATE opportunities
                    SET payload_json = ?, source_url = ?, expires_at = ?
                    WHERE id = ?
                    """,
                    (
                        stored.model_dump_json(),
                        stored.source_url,
                        stored.expires_at.isoformat() if stored.expires_at else None,
                        stored.id,
                    ),
                )
                return stored, False

            self._conn.execute(
                """
                INSERT INTO opportunities (
                    id, source_id, canonical_hash, domain, payload_json,
                    source_url, verified_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.id,
                    item.source_id,
                    c_hash,
                    item.domain.value,
                    item.model_dump_json(),
                    item.source_url,
                    None,
                    item.expires_at.isoformat() if item.expires_at else None,
                ),
            )
            return item.model_copy(deep=True), True

    def list_opportunities(
        self, *, domain: OpportunityDomain | None = None
    ) -> list[RawOpportunity]:
        with self._lock:
            if domain is not None:
                rows = self._conn.execute(
                    "SELECT payload_json FROM opportunities WHERE domain = ?",
                    (domain.value,),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT payload_json FROM opportunities").fetchall()
        return [RawOpportunity.model_validate_json(r["payload_json"]) for r in rows]

    def get_opportunity_by_id_or_url(self, target: str) -> RawOpportunity | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM opportunities WHERE id = ? OR source_url = ?",
                (target, target),
            ).fetchone()
            return RawOpportunity.model_validate_json(row["payload_json"]) if row else None

    def mark_verified(self, opportunity_id: str, verified_at: datetime) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE opportunities SET verified_at = ? WHERE id = ?",
                (verified_at.isoformat(), opportunity_id),
            )

    def save_watch(self, watch: WatchRecord) -> WatchRecord:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO watches (
                    id, org_id, agent_id, criteria_json, min_score,
                    schedule, callback_url, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    watch.id,
                    watch.org_id,
                    watch.agent_id,
                    watch.criteria.model_dump_json(),
                    watch.min_score,
                    watch.schedule,
                    watch.callback_url,
                    watch.status,
                ),
            )
            return watch.model_copy(deep=True)

    def list_active_watches(self) -> list[WatchRecord]:
        return self.list_watches(status="active")

    def list_watches(self, *, status: str | None = None) -> list[WatchRecord]:
        with self._lock:
            if status is not None:
                rows = self._conn.execute(
                    "SELECT * FROM watches WHERE status = ?", (status,)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM watches").fetchall()
        return [
            WatchRecord(
                id=r["id"],
                org_id=r["org_id"],
                agent_id=r["agent_id"],
                criteria=SearchCriteria.model_validate_json(r["criteria_json"]),
                min_score=r["min_score"],
                schedule=r["schedule"],
                callback_url=r["callback_url"],
                status=r["status"],
                created_at=datetime.now(UTC),
            )
            for r in rows
        ]

    def update_watch_status(self, watch_id: str, status: str) -> WatchRecord | None:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE watches SET status = ? WHERE id = ?", (status, watch_id)
            )
            if cur.rowcount == 0:
                return None
            r = self._conn.execute(
                "SELECT * FROM watches WHERE id = ?", (watch_id,)
            ).fetchone()
            if r is None:
                return None
            return WatchRecord(
                id=r["id"],
                org_id=r["org_id"],
                agent_id=r["agent_id"],
                criteria=SearchCriteria.model_validate_json(r["criteria_json"]),
                min_score=r["min_score"],
                schedule=r["schedule"],
                callback_url=r["callback_url"],
                status=r["status"],
                created_at=datetime.now(UTC),
            )

    def was_delivered(self, watch_id: str, opportunity_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM deliveries WHERE watch_id = ? AND opportunity_id = ?",
                (watch_id, opportunity_id),
            ).fetchone()
            return row is not None

    def record_delivery(self, delivery: WatchDelivery) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO deliveries (
                    id, watch_id, opportunity_id, fit_score, sent_at, task_id
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    delivery.id,
                    delivery.watch_id,
                    delivery.opportunity_id,
                    delivery.fit_score,
                    delivery.sent_at.isoformat(),
                    delivery.task_id,
                ),
            )

    def ping(self) -> bool:
        """Check SQLite connection readiness with a lightweight SELECT 1 probe."""
        try:
            with self._lock:
                self._conn.execute("SELECT 1").fetchone()
            return True
        except Exception:
            return False

    def close(self) -> None:
        with self._lock:
            self._conn.close()
