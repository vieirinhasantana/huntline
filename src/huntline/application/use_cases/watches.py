"""Continuous radar watch creation and notification delivery use cases."""

from __future__ import annotations

from datetime import UTC, datetime

from core_a2a import uuid7

from huntline.application.use_cases.discovery import DiscoveryUseCases
from huntline.domain.entities import SearchCriteria, WatchDelivery, WatchRecord
from huntline.domain.ports import AlertDispatcher, HuntlineRepository


class WatchUseCases:
    """Manages radar watch registration and deduplicated webhook alerting."""

    def __init__(
        self,
        *,
        store: HuntlineRepository,
        discovery: DiscoveryUseCases,
        dispatcher: AlertDispatcher | None = None,
    ) -> None:
        self._store = store
        self._discovery = discovery
        self._dispatcher = dispatcher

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

    async def run_watches_once(self, *, now: datetime | None = None) -> list[WatchDelivery]:
        """Evaluate all active watches and push new matches via AlertDispatcher."""
        if self._dispatcher is None:
            raise RuntimeError("AlertDispatcher is not configured")

        now_dt = now or datetime.now(UTC)
        deliveries: list[WatchDelivery] = []
        for watch in self._store.list_active_watches():
            matches = [
                m
                for m in self._discovery.search(watch.criteria, now=now_dt)
                if m.fit_score >= watch.min_score
                and not self._store.was_delivered(watch.id, m.id)
            ]
            if not matches:
                continue

            task_id = uuid7()
            ok = await self._dispatcher.notify_watch_matches(
                task_id=task_id,
                watch=watch,
                matches=matches,
                criteria_payload=watch.criteria.model_dump(mode="json"),
                now=now_dt,
            )
            for match in matches:
                dlv = WatchDelivery(
                    watch_id=watch.id,
                    opportunity_id=match.id,
                    fit_score=match.fit_score,
                    delivered=ok,
                    task_id=task_id,
                    sent_at=now_dt,
                )
                if ok:
                    self._store.record_delivery(dlv)
                deliveries.append(dlv)
        return deliveries
