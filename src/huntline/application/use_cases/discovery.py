"""Connector synchronization and opportunity search use cases with fault isolation."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from huntline.domain.entities import QualifiedOpportunity, RawOpportunity, SearchCriteria
from huntline.domain.pipeline import qualify_opportunities
from huntline.domain.ports import HuntlineRepository, SourceConnector

logger = logging.getLogger(__name__)


class DiscoveryUseCases:
    """Coordinates connector ingestion and deterministic opportunity qualification."""

    def __init__(
        self,
        *,
        store: HuntlineRepository,
        connectors: list[SourceConnector] | None = None,
        max_concurrency: int = 8,
    ) -> None:
        self._store = store
        self._max_concurrency = max(1, max_concurrency)
        self._connectors: list[SourceConnector] = list(connectors or [])
        for conn in self._connectors:
            self._store.upsert_source(
                source_id=conn.source_id, name=conn.source_id, source_type=conn.source_type
            )

    def register_connector(self, connector: SourceConnector) -> None:
        self._connectors.append(connector)
        self._store.upsert_source(
            source_id=connector.source_id,
            name=connector.source_id,
            source_type=connector.source_type,
        )

    def _persist_connector_batch(
        self, conn: SourceConnector, items: list[RawOpportunity], now: datetime
    ) -> int:
        ingested = 0
        for item in items:
            _, created = self._store.upsert_opportunity(item)
            if created:
                ingested += 1
        self._store.upsert_source(
            source_id=conn.source_id,
            name=conn.source_id,
            source_type=conn.source_type,
            last_sync_at=now,
        )
        return ingested

    async def sync_sources(
        self,
        *,
        max_concurrency: int | None = None,
        fail_fast: bool = False,
    ) -> int:
        """Fetch all registered connectors concurrently and upsert deduplicated records."""
        if not self._connectors:
            return 0
        limit = max(1, max_concurrency or self._max_concurrency)
        sem = asyncio.Semaphore(limit)
        now = datetime.now(UTC)

        async def _fetch_one(
            conn: SourceConnector,
        ) -> tuple[SourceConnector, list[RawOpportunity]] | None:
            try:
                async with sem:
                    items = await conn.fetch()
                return conn, items
            except Exception as exc:
                if fail_fast:
                    raise
                logger.warning("Connector %s sync failed: %s", conn.source_id, exc)
                return None

        raw_batches = await asyncio.gather(*(_fetch_one(conn) for conn in self._connectors))
        batches = [batch for batch in raw_batches if batch is not None]

        def _persist_all() -> int:
            return sum(
                self._persist_connector_batch(conn, items, now) for conn, items in batches
            )

        return await asyncio.to_thread(_persist_all)

    def search(
        self, criteria: SearchCriteria, *, now: datetime | None = None
    ) -> list[QualifiedOpportunity]:
        """Run deterministic hard filtering and scoring over indexed opportunities."""
        candidates = self._store.list_opportunities(domain=criteria.domain)
        return qualify_opportunities(candidates, criteria, now=now)
