"""FastAPI dual-protocol application entrypoint for huntline-oss."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from core_a2a import (
    A2AServer,
    A2ATokenVerifier,
    WebhookDispatcher,
    build_a2a_token_verifier,
)
from core_mcp import (
    DualTransportMCPServer,
    TokenVerifier,
    build_mcp_token_verifier,
    create_dual_protocol_app,
)
from core_x402 import (
    HTTPFacilitatorClient,
    InMemoryFacilitator,
    PaymentVerifier,
    X402Middleware,
    X402RoutePrice,
    create_x402_replay_store,
)
from fastapi import FastAPI

from huntline.domain.ports import SourceConnector
from huntline.infrastructure.config import HuntlineSettings, ensure_parent_dir
from huntline.infrastructure.connectors import A2ARegistryConnector, RSSFeedConnector
from huntline.infrastructure.persistence import is_postgres_dsn, normalize_sqlite_path
from huntline.interfaces.a2a_skills import register_a2a_skills
from huntline.interfaces.container import HuntlineContainer, build_container
from huntline.interfaces.http_routes import build_oss_router
from huntline.interfaces.mcp_tools import register_mcp_tools


def _read_optional_pem(path_str: str | None) -> str | None:
    if not path_str:
        return None
    file_path = Path(path_str)
    return file_path.read_text(encoding="utf-8") if file_path.is_file() else None


def _build_env_verifiers(
    settings: HuntlineSettings,
) -> tuple[TokenVerifier | None, A2ATokenVerifier | None, bool]:
    api_keys = list(settings.auth_api_keys)
    if (
        settings.auth_require
        and not api_keys
        and not settings.auth_jwt_public_key_path
        and settings.api_key
    ):
        api_keys = [settings.api_key]
    jwt_pub = _read_optional_pem(settings.auth_jwt_public_key_path)
    effective_require_auth = bool(settings.auth_require or api_keys or jwt_pub)
    mcp_verifier = build_mcp_token_verifier(
        api_keys=api_keys,
        jwt_public_key=jwt_pub,
        jwt_issuer=settings.auth_jwt_issuer,
        jwt_audience=settings.auth_jwt_audience,
        default_agent_id=settings.agent_id,
        default_org_id=settings.org_id,
    )
    a2a_verifier = build_a2a_token_verifier(
        api_keys=api_keys,
        jwt_public_key=jwt_pub,
        jwt_issuer=settings.auth_jwt_issuer,
        jwt_audience=settings.auth_jwt_audience,
    )
    return mcp_verifier, a2a_verifier, effective_require_auth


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


def _attach_x402_middleware(
    app: FastAPI,
    container: HuntlineContainer,
    *,
    dsn: str,
    x402_pay_to: str | None,
    x402_price_micros: int,
    x402_network: str,
    x402_asset: str,
    x402_verifier: PaymentVerifier | None,
    x402_facilitator_url: str | None,
    x402_facilitator_api_key: str | None,
    http_transport: httpx.AsyncBaseTransport | None,
) -> PaymentVerifier | None:
    if not (x402_pay_to and x402_price_micros > 0):
        return None
    replay_store = create_x402_replay_store(None if dsn == ":memory:" else dsn)
    container.x402_replay_store = replay_store
    if x402_verifier is not None:
        verifier: PaymentVerifier = x402_verifier
    elif x402_facilitator_url:
        verifier = HTTPFacilitatorClient(
            x402_facilitator_url,
            api_key=x402_facilitator_api_key,
            transport=http_transport,
            replay_store=replay_store,
        )
    else:
        verifier = InMemoryFacilitator(replay_store=replay_store)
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
    return verifier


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
    x402_facilitator_url: str | None = None,
    x402_facilitator_api_key: str | None = None,
    mcp_token_verifier: TokenVerifier | None = None,
    a2a_auth_verifier: A2ATokenVerifier | None = None,
    require_auth: bool = False,
    cors_allow_origins: Sequence[str] = (),
    rate_limit_rpm: int | None = None,
    max_request_body_bytes: int | None = 1_048_576,
) -> FastAPI:
    """Create a standalone Huntline OSS dual-protocol (MCP + A2A) FastAPI app."""
    dsn = database_url if database_url is not None else db_path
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
        token_verifier=mcp_token_verifier,
        require_auth=require_auth,
        protected_paths=("/mcp", "/oss"),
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
        store=container.a2a_store,
        auth_verifier=a2a_auth_verifier,
        require_auth=require_auth,
    )
    register_a2a_skills(a2a, container.service, default_limit=default_limit)

    oss_router = build_oss_router(container.service)
    app = create_dual_protocol_app(
        title="Huntline OSS",
        version="0.1.0",
        mcp_server=mcp,
        a2a_router=a2a.create_router(),
        extra_routers=[oss_router],
        readiness_checks={"database": container.check_readiness},
        cors_allow_origins=cors_allow_origins,
        rate_limit_rpm=rate_limit_rpm,
        max_request_body_bytes=max_request_body_bytes,
    )
    active_verifier = _attach_x402_middleware(
        app,
        container,
        dsn=dsn,
        x402_pay_to=x402_pay_to,
        x402_price_micros=x402_price_micros,
        x402_network=x402_network,
        x402_asset=x402_asset,
        x402_verifier=x402_verifier,
        x402_facilitator_url=x402_facilitator_url,
        x402_facilitator_api_key=x402_facilitator_api_key,
        http_transport=http_transport,
    )
    orig_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def _managed_lifespan(target_app: FastAPI) -> AsyncIterator[None]:
        async with orig_lifespan(target_app):
            try:
                yield
            finally:
                aclose_a2a = getattr(a2a, "aclose", None)
                if callable(aclose_a2a):
                    await aclose_a2a()
                aclose_x402 = getattr(active_verifier, "aclose", None)
                if callable(aclose_x402):
                    res = aclose_x402()
                    if inspect.isawaitable(res):
                        await res
                await container.aclose()

    app.router.lifespan_context = _managed_lifespan
    app.state.container = container
    app.state.store = container.store
    app.state.a2a_store = container.a2a_store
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
    mcp_verifier, a2a_verifier, require_auth = _build_env_verifiers(settings)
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
        x402_facilitator_url=settings.x402_facilitator_url,
        x402_facilitator_api_key=settings.x402_facilitator_api_key,
        mcp_token_verifier=mcp_verifier,
        a2a_auth_verifier=a2a_verifier,
        require_auth=require_auth,
        cors_allow_origins=settings.cors_allow_origins,
        rate_limit_rpm=settings.rate_limit_rpm,
        max_request_body_bytes=settings.max_request_body_bytes,
    )
    app.state.settings = settings
    return app
