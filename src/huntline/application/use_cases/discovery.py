"""Connector synchronization and opportunity search use cases."""

from __future__ import annotations

from datetime import UTC, datetime

from huntline.domain.entities import QualifiedOpportunity, SearchCriteria
from huntline.domain.pipeline import qualify_opportunities
from huntline.domain.ports import HuntlineRepository, SourceConnector


class DiscoveryUseCases:
    """Coordinates connector ingestion and deterministic opportunity qualification."""

    def __init__(
        self,
        *,
        store: HuntlineRepository,
        connectors: list[SourceConnector] | None = None,
    ) -> None:
        self._store = store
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

    async def sync_sources(self) -> int:
        """Fetch all registered connectors and upsert deduplicated opportunities."""
        ingested = 0
        now = datetime.now(UTC)
        for conn in self._connectors:
            items = await conn.fetch()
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

    def search(
        self, criteria: SearchCriteria, *, now: datetime | None = None
    ) -> list[QualifiedOpportunity]:
        """Run deterministic hard filtering and scoring over indexed opportunities."""
        candidates = self._store.list_opportunities(domain=criteria.domain)
        return qualify_opportunities(candidates, criteria, now=now)
