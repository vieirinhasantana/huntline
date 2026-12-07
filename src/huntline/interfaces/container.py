"""Dependency injection composition root for huntline-oss."""

from __future__ import annotations

from dataclasses import dataclass

import httpx
from core_a2a import TaskStore, WebhookDispatcher, create_task_store
from core_auth import RevocationStore, create_revocation_store
from core_x402 import X402ReplayStore

from huntline.application.service import HuntlineService
from huntline.domain.ports import HuntlineRepository, SourceConnector
from huntline.infrastructure.gateways.http_probe import HttpxTargetProbe
from huntline.infrastructure.gateways.webhook_alert_dispatcher import A2AWebhookAlertDispatcher
from huntline.infrastructure.persistence.factory import create_huntline_store


@dataclass(slots=True)
class HuntlineContainer:
    """Holds wired infrastructure and application dependencies."""

    store: HuntlineRepository
    a2a_store: TaskStore
    revocation_store: RevocationStore
    probe: HttpxTargetProbe
    dispatcher: A2AWebhookAlertDispatcher
    service: HuntlineService
    x402_replay_store: X402ReplayStore | None = None

    def check_readiness(self) -> bool:
        """Check backing database connectivity for /ready health probes."""
        ping = getattr(self.store, "ping", None)
        return bool(ping()) if callable(ping) else True

    async def aclose(self) -> None:
        """Close pooled HTTP probe/dispatcher clients and persistence stores."""
        await self.probe.aclose()
        await self.dispatcher.aclose()
        close_a2a = getattr(self.a2a_store, "close", None)
        if callable(close_a2a):
            close_a2a()
        close_rev = getattr(self.revocation_store, "close", None)
        if callable(close_rev):
            close_rev()
        close_replay = getattr(self.x402_replay_store, "close", None)
        if callable(close_replay):
            close_replay()
        close_store = getattr(self.store, "close", None)
        if callable(close_store):
            close_store()


def build_container(
    *,
    db_path: str = ":memory:",
    database_url: str | None = None,
    connectors: list[SourceConnector] | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    webhook_dispatcher: WebhookDispatcher | None = None,
    webhook_hmac_secret: str | None = None,
    revocation_store: RevocationStore | None = None,
    db_pool_min_size: int = 1,
    db_pool_max_size: int = 10,
) -> HuntlineContainer:
    """Instantiate SQLite or PostgreSQL adapters and wire them into HuntlineService."""
    dsn = database_url if database_url is not None else db_path
    store = create_huntline_store(
        dsn, pool_min_size=db_pool_min_size, pool_max_size=db_pool_max_size
    )
    a2a_store = create_task_store(dsn)
    resolved_revocation = revocation_store or create_revocation_store(dsn)
    probe = HttpxTargetProbe(transport=http_transport)
    resolved_dispatcher = webhook_dispatcher or WebhookDispatcher(
        hmac_secret=webhook_hmac_secret,
        transport=http_transport,
    )
    dispatcher = A2AWebhookAlertDispatcher(resolved_dispatcher)
    service = HuntlineService(
        store=store,
        connectors=connectors,
        target_probe=probe,
        alert_dispatcher=dispatcher,
    )
    return HuntlineContainer(
        store=store,
        a2a_store=a2a_store,
        revocation_store=resolved_revocation,
        probe=probe,
        dispatcher=dispatcher,
        service=service,
    )
