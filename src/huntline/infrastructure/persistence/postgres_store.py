"""Thread-safe PostgreSQL repository adapter with lock-free connection pooling."""

from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from core_ledger.infrastructure.migrations import Migration, apply_postgres_migrations

from huntline.domain.entities import (
    OpportunityDomain,
    RawOpportunity,
    SearchCriteria,
    WatchDelivery,
    WatchRecord,
)
from huntline.domain.pipeline import canonical_opportunity_hash
from huntline.infrastructure.persistence.postgres_connection import (
    PostgresConnectionPool,
    pg_execute,
    pg_fetchall,
    pg_fetchone,
)

_PG_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS sources (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        type TEXT NOT NULL,
        config_json TEXT NOT NULL,
        rate_limit INTEGER NOT NULL,
        last_sync_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS opportunities (
        id TEXT PRIMARY KEY,
        source_id TEXT NOT NULL,
        canonical_hash TEXT NOT NULL UNIQUE,
        domain TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        source_url TEXT NOT NULL,
        verified_at TEXT,
        expires_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS watches (
        id TEXT PRIMARY KEY,
        org_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        criteria_json TEXT NOT NULL,
        min_score INTEGER NOT NULL,
        schedule TEXT NOT NULL,
        callback_url TEXT NOT NULL,
        status TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS deliveries (
        id TEXT PRIMARY KEY,
        watch_id TEXT NOT NULL,
        opportunity_id TEXT NOT NULL,
        fit_score INTEGER NOT NULL,
        sent_at TEXT NOT NULL,
        task_id TEXT NOT NULL,
        UNIQUE(watch_id, opportunity_id)
    )
    """,
)


_PG_STORE_MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        name="initial_huntline_schema",
        statements=_PG_SCHEMA_STATEMENTS,
    ),
    Migration(
        version=2,
        name="huntline_production_indexes",
        statements=(
            """
            CREATE INDEX IF NOT EXISTS idx_opportunities_domain_source
                ON opportunities (domain, source_id)
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_watches_status_agent
                ON watches (status, agent_id)
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_deliveries_watch_sent
                ON deliveries (watch_id, sent_at)
            """,
        ),
    ),
)


class PostgresHuntlineStore:
    """Thread-safe PostgreSQL store implementing HuntlineRepository."""

    def __init__(
        self,
        dsn: str = "",
        *,
        conn: Any | None = None,
        pool: PostgresConnectionPool | None = None,
        pool_min_size: int = 1,
        pool_max_size: int = 10,
    ) -> None:
        if conn is None and pool is None and not dsn:
            raise ValueError("Provide a PostgreSQL DSN, pool, or an explicit DB-API connection")
        self._dsn = dsn
        self._direct_lock = threading.RLock()
        self._direct_conn = conn
        self._pool = (
            pool
            if pool is not None
            else (
                PostgresConnectionPool(dsn, min_size=pool_min_size, max_size=pool_max_size)
                if conn is None
                else None
            )
        )
        self._owns_pool = conn is None and pool is None
        with self._borrow_conn() as active:
            apply_postgres_migrations(active, _PG_STORE_MIGRATIONS, scope="huntline_store")

    @contextmanager
    def scheduler_lease(self, lock_name: str = "huntline:watch_scheduler") -> Iterator[bool]:
        """Try acquiring a PostgreSQL advisory lock so only one worker polls watches."""
        with self._borrow_conn() as conn:
            row = pg_fetchone(
                conn,
                "SELECT pg_try_advisory_lock(hashtext(%s)) AS acquired",
                (lock_name,),
            )
            acquired = bool(row["acquired"]) if row is not None else False
            try:
                yield acquired
            finally:
                if acquired:
                    with contextlib.suppress(Exception):
                        pg_execute(conn, "SELECT pg_advisory_unlock(hashtext(%s))", (lock_name,))

    @contextmanager
    def _borrow_conn(self) -> Iterator[Any]:
        if self._direct_conn is not None:
            with self._direct_lock:
                yield self._direct_conn
            return
        assert self._pool is not None
        with self._pool.connection() as pooled:
            yield pooled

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
        with self._borrow_conn() as conn:
            pg_execute(
                conn,
                """
                INSERT INTO sources (id, name, type, config_json, rate_limit, last_sync_at)
                VALUES (%s, %s, %s, %s, %s, %s)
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
        with self._borrow_conn() as conn:
            existing = pg_fetchone(
                conn,
                "SELECT id FROM opportunities WHERE canonical_hash = %s",
                (c_hash,),
            )
            if existing is not None:
                stored = item.model_copy(update={"id": existing["id"]})
                pg_execute(
                    conn,
                    """
                    UPDATE opportunities
                    SET payload_json = %s, source_url = %s, expires_at = %s
                    WHERE id = %s
                    """,
                    (
                        stored.model_dump_json(),
                        stored.source_url,
                        stored.expires_at.isoformat() if stored.expires_at else None,
                        stored.id,
                    ),
                )
                return stored, False

            pg_execute(
                conn,
                """
                INSERT INTO opportunities (
                    id, source_id, canonical_hash, domain, payload_json,
                    source_url, verified_at, expires_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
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
        with self._borrow_conn() as conn:
            if domain is not None:
                rows = pg_fetchall(
                    conn,
                    "SELECT payload_json FROM opportunities WHERE domain = %s",
                    (domain.value,),
                )
            else:
                rows = pg_fetchall(conn, "SELECT payload_json FROM opportunities")
        return [RawOpportunity.model_validate_json(r["payload_json"]) for r in rows]

    def get_opportunity_by_id_or_url(self, target: str) -> RawOpportunity | None:
        with self._borrow_conn() as conn:
            row = pg_fetchone(
                conn,
                "SELECT payload_json FROM opportunities WHERE id = %s OR source_url = %s",
                (target, target),
            )
            return RawOpportunity.model_validate_json(row["payload_json"]) if row else None

    def mark_verified(self, opportunity_id: str, verified_at: datetime) -> None:
        with self._borrow_conn() as conn:
            pg_execute(
                conn,
                "UPDATE opportunities SET verified_at = %s WHERE id = %s",
                (verified_at.isoformat(), opportunity_id),
            )

    def save_watch(self, watch: WatchRecord) -> WatchRecord:
        with self._borrow_conn() as conn:
            pg_execute(
                conn,
                """
                INSERT INTO watches (
                    id, org_id, agent_id, criteria_json, min_score,
                    schedule, callback_url, status
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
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
        with self._borrow_conn() as conn:
            if status is not None:
                rows = pg_fetchall(
                    conn, "SELECT * FROM watches WHERE status = %s", (status,)
                )
            else:
                rows = pg_fetchall(conn, "SELECT * FROM watches")
        return [
            WatchRecord(
                id=r["id"],
                org_id=r["org_id"],
                agent_id=r["agent_id"],
                criteria=SearchCriteria.model_validate_json(r["criteria_json"]),
                min_score=int(r["min_score"]),
                schedule=r["schedule"],
                callback_url=r["callback_url"],
                status=r["status"],
                created_at=datetime.now(UTC),
            )
            for r in rows
        ]

    def update_watch_status(self, watch_id: str, status: str) -> WatchRecord | None:
        with self._borrow_conn() as conn:
            row = pg_fetchone(
                conn,
                "UPDATE watches SET status = %s WHERE id = %s RETURNING *",
                (status, watch_id),
            )
            if row is None:
                return None
            return WatchRecord(
                id=row["id"],
                org_id=row["org_id"],
                agent_id=row["agent_id"],
                criteria=SearchCriteria.model_validate_json(row["criteria_json"]),
                min_score=int(row["min_score"]),
                schedule=row["schedule"],
                callback_url=row["callback_url"],
                status=row["status"],
                created_at=datetime.now(UTC),
            )

    def was_delivered(self, watch_id: str, opportunity_id: str) -> bool:
        with self._borrow_conn() as conn:
            row = pg_fetchone(
                conn,
                "SELECT 1 AS hit FROM deliveries WHERE watch_id = %s AND opportunity_id = %s",
                (watch_id, opportunity_id),
            )
            return row is not None

    def record_delivery(self, delivery: WatchDelivery) -> None:
        with self._borrow_conn() as conn:
            pg_execute(
                conn,
                """
                INSERT INTO deliveries (
                    id, watch_id, opportunity_id, fit_score, sent_at, task_id
                ) VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT(watch_id, opportunity_id) DO NOTHING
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
        """Check PostgreSQL connection readiness with a lightweight SELECT 1 probe."""
        try:
            with self._borrow_conn() as conn:
                pg_fetchone(conn, "SELECT 1 AS ok")
            return True
        except Exception:
            return False

    def close(self) -> None:
        with self._direct_lock:
            if self._direct_conn is not None:
                self._direct_conn.close()
            elif self._owns_pool and self._pool is not None:
                self._pool.close()
