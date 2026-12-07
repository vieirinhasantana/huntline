"""Plug-and-play persistence factory selecting SQLite or PostgreSQL from a DSN."""

from __future__ import annotations

from pathlib import Path

from huntline.domain.ports import HuntlineRepository
from huntline.infrastructure.persistence.postgres_connection import (
    is_postgres_dsn,
    normalize_sqlite_path,
)
from huntline.infrastructure.persistence.postgres_store import PostgresHuntlineStore
from huntline.infrastructure.persistence.sqlite_store import HuntlineStore


def create_huntline_store(
    dsn: str | Path = ":memory:",
    *,
    pool_min_size: int = 1,
    pool_max_size: int = 10,
) -> HuntlineRepository:
    """Create PostgresHuntlineStore for postgresql:// DSNs or HuntlineStore otherwise."""
    if is_postgres_dsn(dsn):
        return PostgresHuntlineStore(
            str(dsn), pool_min_size=pool_min_size, pool_max_size=pool_max_size
        )
    return HuntlineStore(normalize_sqlite_path(dsn))
