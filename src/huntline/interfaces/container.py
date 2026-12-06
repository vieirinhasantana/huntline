"""Dependency injection composition root for huntline-oss."""

from __future__ import annotations

from dataclasses import dataclass

import httpx
from core_a2a import WebhookDispatcher

from huntline.application.service import HuntlineService
from huntline.domain.ports import HuntlineRepository, SourceConnector
from huntline.infrastructure.gateways.http_probe import HttpxTargetProbe
from huntline.infrastructure.gateways.webhook_alert_dispatcher import A2AWebhookAlertDispatcher
from huntline.infrastructure.persistence.factory import create_huntline_store


@dataclass(slots=True)
class HuntlineContainer:
    """Holds wired infrastructure and application dependencies."""

    store: HuntlineRepository
    probe: HttpxTargetProbe
    dispatcher: A2AWebhookAlertDispatcher
    service: HuntlineService


def build_container(
    *,
    db_path: str = ":memory:",
    database_url: str | None = None,
    connectors: list[SourceConnector] | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    webhook_dispatcher: WebhookDispatcher | None = None,
) -> HuntlineContainer:
    """Instantiate SQLite or PostgreSQL adapters and wire them into HuntlineService."""
    dsn = database_url if database_url is not None else db_path
    store = create_huntline_store(dsn)
    probe = HttpxTargetProbe(transport=http_transport)
    dispatcher = A2AWebhookAlertDispatcher(webhook_dispatcher)
    service = HuntlineService(
        store=store,
        connectors=connectors,
        target_probe=probe,
        alert_dispatcher=dispatcher,
    )
    return HuntlineContainer(store=store, probe=probe, dispatcher=dispatcher, service=service)
