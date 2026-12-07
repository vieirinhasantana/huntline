"""Application service facade composing Huntline discovery, watch, and verification."""

from __future__ import annotations

from datetime import datetime

from huntline.application.use_cases.discovery import DiscoveryUseCases
from huntline.application.use_cases.verification import TargetVerificationUseCase
from huntline.application.use_cases.watches import WatchUseCases
from huntline.domain.entities import (
    OpportunityDomain,
    QualifiedOpportunity,
    RawOpportunity,
    SearchCriteria,
    VerificationResult,
    WatchDelivery,
    WatchRecord,
)
from huntline.domain.ports import (
    AlertDispatcher,
    HuntlineRepository,
    SourceConnector,
    TargetProbe,
)


class HuntlineService:
    """Manages connectors, search qualification, 24/7 local watches, and verification."""

    def __init__(
        self,
        *,
        store: HuntlineRepository,
        connectors: list[SourceConnector] | None = None,
        target_probe: TargetProbe | None = None,
        alert_dispatcher: AlertDispatcher | None = None,
    ) -> None:
        self.store = store
        self._discovery = DiscoveryUseCases(store=store, connectors=connectors)
        self._watches = WatchUseCases(
            store=store, discovery=self._discovery, dispatcher=alert_dispatcher
        )
        self._verification = TargetVerificationUseCase(
            store=store, target_probe=target_probe
        )

    def register_connector(self, connector: SourceConnector) -> None:
        self._discovery.register_connector(connector)

    async def sync_sources(
        self,
        *,
        max_concurrency: int | None = None,
        fail_fast: bool = False,
    ) -> int:
        return await self._discovery.sync_sources(
            max_concurrency=max_concurrency, fail_fast=fail_fast
        )

    def search(
        self, criteria: SearchCriteria, *, now: datetime | None = None
    ) -> list[QualifiedOpportunity]:
        return self._discovery.search(criteria, now=now)

    def create_watch(
        self,
        *,
        criteria: SearchCriteria,
        min_score: int = 70,
        schedule: str = "hourly",
        callback_url: str,
        max_monthly_cost: float | None = None,
        org_id: str = "local",
        agent_id: str = "default",
    ) -> WatchRecord:
        return self._watches.create_watch(
            criteria=criteria,
            min_score=min_score,
            schedule=schedule,
            callback_url=callback_url,
            max_monthly_cost=max_monthly_cost,
            org_id=org_id,
            agent_id=agent_id,
        )

    async def run_watches_once(
        self,
        *,
        now: datetime | None = None,
        max_concurrency: int | None = None,
    ) -> list[WatchDelivery]:
        return await self._watches.run_watches_once(now=now, max_concurrency=max_concurrency)

    def list_opportunities(
        self, *, domain: OpportunityDomain | None = None
    ) -> list[RawOpportunity]:
        return self.store.list_opportunities(domain=domain)

    def list_watches(self, *, status: str | None = None) -> list[WatchRecord]:
        return self._watches.list_watches(status=status)

    def update_watch_status(self, watch_id: str, status: str) -> WatchRecord:
        return self._watches.update_watch_status(watch_id, status)

    async def verify_target(
        self, target: str, *, now: datetime | None = None
    ) -> VerificationResult:
        return await self._verification.verify_target(target, now=now)
