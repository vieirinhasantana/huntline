"""FastAPI dual-protocol application entrypoint for huntline-oss."""

from __future__ import annotations

from pathlib import Path

import httpx
from core_a2a import A2AServer, WebhookDispatcher
from core_mcp import DualTransportMCPServer, create_dual_protocol_app
from core_x402 import InMemoryFacilitator, PaymentVerifier, X402Middleware, X402RoutePrice
from fastapi import FastAPI

from huntline.domain.ports import SourceConnector
from huntline.infrastructure.config import HuntlineSettings, ensure_parent_dir
from huntline.infrastructure.connectors import A2ARegistryConnector, RSSFeedConnector
from huntline.infrastructure.persistence import is_postgres_dsn, normalize_sqlite_path
from huntline.interfaces.a2a_skills import register_a2a_skills
from huntline.interfaces.container import build_container
from huntline.interfaces.http_routes import build_oss_router
from huntline.interfaces.mcp_tools import register_mcp_tools


def _connectors_from_settings(
    settings: HuntlineSettings,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> list[SourceConnector]:
    connectors: list[SourceConnector] = []
    for idx, feed_url in enumerate(settings.rss_feeds, start=1):
        connectors.append(
            RSSFeedConnector(
                source_id=f"env-rss-{idx}",
                feed_url=feed_url,
                transport=http_transport,
            )
        )
    if settings.a2a_cards:
        connectors.append(
            A2ARegistryConnector(
                source_id="env-a2a-registry",
                card_urls=settings.a2a_cards,
                transport=http_transport,
            )
        )
    return connectors


def create_app(
    *,
    base_url: str = "http://localhost:8002",
    db_path: str = ":memory:",
    database_url: str | None = None,
    connectors: list[SourceConnector] | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    webhook_dispatcher: WebhookDispatcher | None = None,
    default_limit: int = 10,
    default_agent_id: str = "default",
    default_org_id: str = "local",
    x402_pay_to: str | None = None,
    x402_price_micros: int = 0,
    x402_network: str = "base-sepolia",
    x402_asset: str = "USDC",
    x402_verifier: PaymentVerifier | None = None,
) -> FastAPI:
    """Create a standalone Huntline OSS dual-protocol (MCP + A2A) FastAPI app."""
    container = build_container(
        db_path=db_path,
        database_url=database_url,
        connectors=connectors,
        http_transport=http_transport,
        webhook_dispatcher=webhook_dispatcher,
    )

    mcp = DualTransportMCPServer(
        "huntline-oss",
        instructions="Huntline OSS local discovery, qualification radar, and verification.",
    )
    register_mcp_tools(
        mcp,
        container.service,
        default_limit=default_limit,
        default_agent_id=default_agent_id,
        default_org_id=default_org_id,
    )

    a2a = A2AServer(
        name="Huntline OSS",
        description="Opportunity discovery, filtering, and fit-scoring over local sources.",
        url=f"{base_url.rstrip('/')}/a2a",
        version="0.1.0",
        auth_schemes=["bearer", "x402"],
    )
    register_a2a_skills(a2a, container.service, default_limit=default_limit)

    oss_router = build_oss_router(container.service)
    app = create_dual_protocol_app(
        title="Huntline OSS",
        version="0.1.0",
        mcp_server=mcp,
        a2a_router=a2a.create_router(),
        extra_routers=[oss_router],
    )
    if x402_pay_to and x402_price_micros > 0:
        verifier = x402_verifier or InMemoryFacilitator()
        app.add_middleware(
            X402Middleware,
            routes=[
                X402RoutePrice(
                    path="/a2a/tasks",
                    method="POST",
                    amount_micros=x402_price_micros,
                    pay_to=x402_pay_to,
                    asset=x402_asset,
                    network=x402_network,
                    description="Paid Huntline A2A task execution",
                )
            ],
            verifier=verifier,
        )

    app.state.container = container
    app.state.store = container.store
    app.state.service = container.service
    app.state.mcp = mcp
    app.state.a2a = a2a
    return app


def create_app_from_env(
    env_file: str | Path | None = ".env",
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Bootstrap a Huntline OSS FastAPI app from environment variables and optional .env."""
    settings = HuntlineSettings.from_env(env_file)
    dsn = settings.resolved_database_dsn()
    if not is_postgres_dsn(dsn):
        ensure_parent_dir(normalize_sqlite_path(dsn))
    connectors = _connectors_from_settings(settings, http_transport=http_transport)
    app = create_app(
        base_url=settings.resolved_base_url(),
        db_path=dsn,
        database_url=settings.database_url,
        connectors=connectors,
        http_transport=http_transport,
        default_limit=settings.default_limit,
        default_agent_id=settings.agent_id,
        default_org_id=settings.org_id,
        x402_pay_to=settings.x402_pay_to,
        x402_price_micros=settings.x402_search_price_micros,
        x402_network=settings.x402_network,
        x402_asset=settings.x402_asset,
    )
    app.state.settings = settings
    return app
