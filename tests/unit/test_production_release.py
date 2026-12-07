"""Production v1.0.0 tests for Huntline: guardrails, migrations, and distributed lease."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import httpx
import pytest

from huntline import HuntlineSettings, PostgresHuntlineStore, __version__, create_app_from_env
from huntline.interfaces.app import _run_watch_poll_iteration


class _HuntlineMigCursor:
    def __init__(self, conn: sqlite3.Connection, *, acquire_lock: bool = True) -> None:
        self._conn = conn
        self._acquire_lock = acquire_lock
        self._cur: sqlite3.Cursor | None = None
        self._synthetic: dict[str, object] | None = None
        self.rowcount = 0

    def __enter__(self) -> _HuntlineMigCursor:
        return self

    def __exit__(self, *args: object) -> None:
        if self._cur is not None:
            self._cur.close()

    def execute(self, sql: str, params: tuple[object, ...] = ()) -> None:
        norm = " ".join(sql.split())
        if norm.startswith("SELECT pg_try_advisory_lock"):
            self._synthetic = {"acquired": self._acquire_lock}
            return
        if norm.startswith("SELECT pg_advisory_unlock"):
            self._synthetic = None
            return
        self._synthetic = None
        self._cur = self._conn.execute(sql.replace("%s", "?"), params)
        self.rowcount = self._cur.rowcount

    def fetchone(self) -> dict[str, object] | None:
        if self._synthetic is not None:
            return self._synthetic
        if self._cur is None:
            return None
        row = self._cur.fetchone()
        return dict(row) if row is not None else None

    def fetchall(self) -> list[dict[str, object]]:
        return [dict(r) for r in self._cur.fetchall()] if self._cur is not None else []


class _SharedPgConn:
    def __init__(self, *, acquire_lock: bool = True) -> None:
        self._sqlite = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
        self._sqlite.row_factory = sqlite3.Row
        self.acquire_lock = acquire_lock

    def cursor(self) -> _HuntlineMigCursor:
        return _HuntlineMigCursor(self._sqlite, acquire_lock=self.acquire_lock)

    def close(self) -> None:
        self._sqlite.close()


async def test_huntline_release_version_and_metadata(tmp_path: Path) -> None:
    assert __version__ == "1.0.0"
    env_file = tmp_path / ".env"
    env_file.write_text(f"HUNTLINE_DB_PATH={tmp_path / 'hl.db'}\n", encoding="utf-8")
    app = create_app_from_env(env_file)
    assert app.version == "1.0.0"
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
    ):
        card = await client.get("/.well-known/agent-card.json")
        assert card.status_code == 200
        assert card.json()["version"] == "1.0.0"


def test_huntline_fail_closed_production_validation(tmp_path: Path) -> None:
    env_missing_key = tmp_path / "missing.env"
    env_missing_key.write_text(
        f"HUNTLINE_DB_PATH={tmp_path / 'hl.db'}\n"
        f"HUNTLINE_AUTH_JWT_PUBLIC_KEY_PATH={tmp_path / 'missing_jwt.pub.pem'}\n",
        encoding="utf-8",
    )
    with pytest.raises(FileNotFoundError, match="missing_jwt.pub.pem"):
        create_app_from_env(env_missing_key)

    with pytest.raises(ValueError, match="HUNTLINE_REQUIRE_AUTH=true"):
        HuntlineSettings(auth_require=True).validate_runtime_security()

    with pytest.raises(ValueError, match="requires authentication"):
        HuntlineSettings(
            environment="production",
            database_url="postgresql://u:p@localhost:5432/hl",
        ).validate_runtime_security()

    with pytest.raises(ValueError, match="requires a PostgreSQL DATABASE_URL"):
        HuntlineSettings(
            environment="production",
            auth_require=True,
            auth_api_keys=["hl-prod"],
            db_path="./local.db",
        ).validate_runtime_security()

    HuntlineSettings(
        environment="production",
        auth_require=True,
        auth_api_keys=["hl-prod"],
        database_url="postgresql://u:p@localhost:5432/hl",
        db_pool_min_size=2,
        db_pool_max_size=8,
    ).validate_runtime_security()


async def test_huntline_scoped_migrations_indexes_and_scheduler_lease() -> None:
    conn_ok = _SharedPgConn(acquire_lock=True)
    store_ok = PostgresHuntlineStore(conn=conn_ok)
    rows = conn_ok._sqlite.execute(
        "SELECT scope, version, name FROM agent_suite_schema_migrations ORDER BY version"
    ).fetchall()
    assert [(r["scope"], r["version"], r["name"]) for r in rows] == [
        ("huntline_store", 1, "initial_huntline_schema"),
        ("huntline_store", 2, "huntline_production_indexes"),
    ]
    indexes = {
        r["name"]
        for r in conn_ok._sqlite.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        ).fetchall()
    }
    assert {
        "idx_opportunities_domain_source",
        "idx_watches_status_agent",
        "idx_deliveries_watch_sent",
    }.issubset(indexes)

    class _CountingService:
        def __init__(self) -> None:
            self.calls = 0

        async def sync_sources(self) -> int:
            self.calls += 1
            return 0

        async def run_watches_once(self) -> int:
            self.calls += 1
            return 0

    svc = _CountingService()
    ran = await _run_watch_poll_iteration(svc, store_ok)  # type: ignore[arg-type]
    assert ran is True
    assert svc.calls == 2
    store_ok.close()

    conn_busy = _SharedPgConn(acquire_lock=False)
    store_busy = PostgresHuntlineStore(conn=conn_busy)
    ran_busy = await _run_watch_poll_iteration(svc, store_busy)  # type: ignore[arg-type]
    assert ran_busy is False
    assert svc.calls == 2
    store_busy.close()
