"""Continuous radar watch creation and resilient concurrent notification delivery."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from core_a2a import uuid7

from huntline.application.use_cases.discovery import DiscoveryUseCases
from huntline.domain.entities import (
    QualifiedOpportunity,
    SearchCriteria,
    WatchDelivery,
    WatchRecord,
)
from huntline.domain.ports import AlertDispatcher, HuntlineRepository

logger = logging.getLogger(__name__)


_VALID_WATCH_STATUSES = frozenset({"active", "paused", "cancelled"})


class WatchUseCases:
    """Manages radar watch registration and deduplicated concurrent webhook alerting."""

    def __init__(
        self,
        *,
        store: HuntlineRepository,
        discovery: DiscoveryUseCases,
        dispatcher: AlertDispatcher | None = None,
        max_concurrency: int = 8,
    ) -> None:
        self._store = store
        self._discovery = discovery
        self._dispatcher = dispatcher
        self._max_concurrency = max(1, max_concurrency)

    def list_watches(self, *, status: str | None = None) -> list[WatchRecord]:
        return self._store.list_watches(status=status)

    def update_watch_status(self, watch_id: str, status: str) -> WatchRecord:
        normalized = status.strip().lower()
        if normalized not in _VALID_WATCH_STATUSES:
            raise ValueError(
                f"Invalid watch status {status!r}; expected one of {sorted(_VALID_WATCH_STATUSES)}"
            )
        updated = self._store.update_watch_status(watch_id, normalized)
        if updated is None:
            raise KeyError(f"Watch {watch_id!r} not found")
        return updated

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
        watch = WatchRecord(
            org_id=org_id,
            agent_id=agent_id,
            criteria=criteria,
            min_score=min_score,
            schedule=schedule,
            callback_url=callback_url,
            max_monthly_cost=max_monthly_cost,
        )
        return self._store.save_watch(watch)

    def _collect_pending_watches(
        self, now_dt: datetime
    ) -> list[tuple[WatchRecord, list[QualifiedOpportunity]]]:
        pending: list[tuple[WatchRecord, list[QualifiedOpportunity]]] = []
        for watch in self._store.list_active_watches():
            matches = [
                m
                for m in self._discovery.search(watch.criteria, now=now_dt)
                if m.fit_score >= watch.min_score
                and not self._store.was_delivered(watch.id, m.id)
            ]
            if matches:
                pending.append((watch, matches))
        return pending

    def _record_deliveries(self, deliveries: list[WatchDelivery]) -> None:
        for dlv in deliveries:
            if dlv.delivered:
                self._store.record_delivery(dlv)

    async def run_watches_once(
        self,
        *,
        now: datetime | None = None,
        max_concurrency: int | None = None,
    ) -> list[WatchDelivery]:
        """Evaluate all active watches and push new matches concurrently with fault isolation."""
        if self._dispatcher is None:
            raise RuntimeError("AlertDispatcher is not configured")

        dispatcher = self._dispatcher
        now_dt = now or datetime.now(UTC)
        pending = await asyncio.to_thread(self._collect_pending_watches, now_dt)
        if not pending:
            return []

        sem = asyncio.Semaphore(max(1, max_concurrency or self._max_concurrency))

        async def _dispatch_one(
            watch: WatchRecord, matches: list[QualifiedOpportunity]
        ) -> list[WatchDelivery]:
            task_id = uuid7()
            try:
                async with sem:
                    ok = await dispatcher.notify_watch_matches(
                        task_id=task_id,
                        watch=watch,
                        matches=matches,
                        criteria_payload=watch.criteria.model_dump(mode="json"),
                        now=now_dt,
                    )
            except Exception as exc:
                logger.warning("Watch %s webhook dispatch failed: %s", watch.id, exc)
                ok = False

            batch = [
                WatchDelivery(
                    watch_id=watch.id,
                    opportunity_id=match.id,
                    fit_score=match.fit_score,
                    delivered=ok,
                    task_id=task_id,
                    sent_at=now_dt,
                )
                for match in matches
            ]
            await asyncio.to_thread(self._record_deliveries, batch)
            return batch

        nested = await asyncio.gather(*(_dispatch_one(w, m) for w, m in pending))
        return [dlv for group in nested for dlv in group]
