"""Domain ports (Protocols) decoupling Huntline use cases from adapters."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from huntline.domain.entities import (
    OpportunityDomain,
    QualifiedOpportunity,
    RawOpportunity,
    WatchDelivery,
    WatchRecord,
)


@runtime_checkable
class SourceConnector(Protocol):
    """Interface for pluggable local discovery connectors in huntline-oss."""

    source_id: str
    source_type: str

    async def fetch(self) -> list[RawOpportunity]: ...


@runtime_checkable
class HuntlineRepository(Protocol):
    """Persistence port for indexed sources, opportunities, watches, and deliveries."""

    def upsert_source(
        self,
        *,
        source_id: str,
        name: str,
        source_type: str,
        config: dict[str, object] | None = None,
        rate_limit: int = 60,
        last_sync_at: datetime | None = None,
    ) -> None: ...

    def upsert_opportunity(self, item: RawOpportunity) -> tuple[RawOpportunity, bool]: ...

    def list_opportunities(
        self, *, domain: OpportunityDomain | None = None
    ) -> list[RawOpportunity]: ...

    def get_opportunity_by_id_or_url(self, target: str) -> RawOpportunity | None: ...

    def mark_verified(self, opportunity_id: str, verified_at: datetime) -> None: ...

    def save_watch(self, watch: WatchRecord) -> WatchRecord: ...

    def list_active_watches(self) -> list[WatchRecord]: ...

    def list_watches(self, *, status: str | None = None) -> list[WatchRecord]: ...

    def update_watch_status(self, watch_id: str, status: str) -> WatchRecord | None: ...

    def was_delivered(self, watch_id: str, opportunity_id: str) -> bool: ...

    def record_delivery(self, delivery: WatchDelivery) -> None: ...


@dataclass(slots=True)
class ProbeOutcome:
    """Result of probing a live target URL."""

    reachable: bool
    status_code: int | None
    reason: str


@runtime_checkable
class TargetProbe(Protocol):
    """Port checking HTTP reachability of an opportunity or Agent Card URL."""

    @property
    def allow_private_hosts(self) -> bool: ...

    async def probe(self, url: str) -> ProbeOutcome: ...


@runtime_checkable
class AlertDispatcher(Protocol):
    """Port dispatching watch match notifications to a callback URL."""

    async def notify_watch_matches(
        self,
        *,
        task_id: str,
        watch: WatchRecord,
        matches: list[QualifiedOpportunity],
        criteria_payload: dict[str, Any],
        now: datetime,
    ) -> bool: ...
