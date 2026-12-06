"""Persistence adapters and plug-and-play DSN factory for huntline-oss."""

from huntline.infrastructure.persistence.factory import create_huntline_store
from huntline.infrastructure.persistence.postgres_connection import (
    is_postgres_dsn,
    normalize_sqlite_path,
)
from huntline.infrastructure.persistence.postgres_store import PostgresHuntlineStore
from huntline.infrastructure.persistence.sqlite_store import HuntlineStore

__all__ = [
    "HuntlineStore",
    "PostgresHuntlineStore",
    "create_huntline_store",
    "is_postgres_dsn",
    "normalize_sqlite_path",
]
