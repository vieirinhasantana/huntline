"""Unit tests for Huntline plug-and-play PostgreSQL store and DSN factory."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any

from huntline import (
    HuntlineService,
    HuntlineSettings,
    HuntlineStore,
    OpportunityDomain,
    PostgresHuntlineStore,
    RawOpportunity,
    SearchCriteria,
    WatchDelivery,
    WatchRecord,
    create_huntline_store,
)


class _FakePgCursor:
    def __init__(self, sqlite_conn: sqlite3.Connection) -> None:
        self._conn = sqlite_conn
        self._cur: sqlite3.Cursor | None = None

    def __enter__(self) -> _FakePgCursor:
        return self

    def __exit__(self, *args: object) -> None:
        if self._cur is not None:
            self._cur.close()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        self._cur = self._conn.execute(sql.replace("%s", "?"), params)

    def fetchone(self) -> dict[str, Any] | None:
        if self._cur is None:
            return None
        row = self._cur.fetchone()
        return dict(row) if row is not None else None

    def fetchall(self) -> list[dict[str, Any]]:
        if self._cur is None:
            return []
        return [dict(r) for r in self._cur.fetchall()]


class _FakePgConnection:
    def __init__(self) -> None:
        self._sqlite = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
        self._sqlite.row_factory = sqlite3.Row

    def cursor(self) -> _FakePgCursor:
        return _FakePgCursor(self._sqlite)

    def close(self) -> None:
        self._sqlite.close()


def test_huntline_dsn_routing_and_settings_precedence() -> None:
    sqlite_store = create_huntline_store("sqlite:///:memory:")
    assert isinstance(sqlite_store, HuntlineStore)
    sqlite_store.close()

    s_generic = HuntlineSettings.from_env(
        None, environ={"DATABASE_URL": "postgresql://u:p@db:5432/huntline"}
    )
    assert s_generic.resolved_database_dsn() == "postgresql://u:p@db:5432/huntline"

    s_specific = HuntlineSettings.from_env(
        None,
        environ={
            "DATABASE_URL": "postgresql://u:p@db:5432/shared",
            "HUNTLINE_DATABASE_URL": "postgresql://u:p@db:5432/huntline_only",
        },
    )
    assert s_specific.resolved_database_dsn() == "postgresql://u:p@db:5432/huntline_only"


def test_postgres_huntline_store_full_contract() -> None:
    store = PostgresHuntlineStore(conn=_FakePgConnection())
    now = datetime.now(UTC)

    store.upsert_source(source_id="src-1", name="RSS", source_type="rss", last_sync_at=now)
    opp = RawOpportunity(
        source_id="src-1",
        domain=OpportunityDomain.TENDERS,
        title="Open Source AI Platform",
        entity="GovBR",
        source_url="https://tenders.example.com/99",
        region="BR",
        stack=["python"],
        published_at=now,
    )
    stored, created = store.upsert_opportunity(opp)
    assert created is True
    _, created_dup = store.upsert_opportunity(opp.model_copy(update={"id": "other-id"}))
    assert created_dup is False

    service = HuntlineService(store=store)
    found = service.search(SearchCriteria(domain=OpportunityDomain.TENDERS, region="BR"), now=now)
    assert len(found) == 1
    assert found[0].id == stored.id
    assert store.get_opportunity_by_id_or_url(stored.id) is not None
    store.mark_verified(stored.id, now)

    watch = store.save_watch(
        WatchRecord(
            criteria=SearchCriteria(domain=OpportunityDomain.TENDERS),
            callback_url="https://hooks.example.com/huntline",
        )
    )
    assert len(store.list_active_watches()) == 1
    assert store.was_delivered(watch.id, stored.id) is False

    dlv = WatchDelivery(
        watch_id=watch.id,
        opportunity_id=stored.id,
        fit_score=80,
        delivered=True,
        task_id="task-1",
        sent_at=now,
    )
    store.record_delivery(dlv)
    store.record_delivery(dlv)  # ON CONFLICT DO NOTHING idempotency
    assert store.was_delivered(watch.id, stored.id) is True
    store.close()
