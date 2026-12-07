"""FastAPI dual-protocol application entrypoint for huntline-oss."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import os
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
from core_auth import PublicKeyInput, RevocationStore, create_revocation_store
from core_mcp import (
    DualTransportMCPServer,
    OAuthProtectedResourceMetadata,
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

from huntline._version import __version__
from huntline.application.service import HuntlineService
from huntline.domain.ports import SourceConnector
from huntline.infrastructure.config import HuntlineSettings, ensure_parent_dir
from huntline.infrastructure.connectors import (
    A2ARegistryConnector,
    GitHubIssuesConnector,
    JSONAPIConnector,
    RSSFeedConnector,
)
from huntline.infrastructure.persistence import is_postgres_dsn, normalize_sqlite_path
from huntline.interfaces.a2a_skills import register_a2a_skills
from huntline.interfaces.container import HuntlineContainer, build_container
from huntline.interfaces.http_routes import build_oss_router
from huntline.interfaces.mcp_tools import register_mcp_tools

logger = logging.getLogger(__name__)


def _read_optional_pem(path_str: str | None) -> str | None:
    if not path_str:
        return None
    file_path = Path(path_str)
    if not file_path.is_file():
        raise FileNotFoundError(f"Configured key file not found: {path_str}")
    return file_path.read_text(encoding="utf-8")


def _build_env_verifiers(
    settings: HuntlineSettings,
    *,
    revocation_store: RevocationStore,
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
        revocation_store=revocation_store,
        default_agent_id=settings.agent_id,
        default_org_id=settings.org_id,
    )
    a2a_verifier = build_a2a_token_verifier(
        api_keys=api_keys,
        jwt_public_key=jwt_pub,
        jwt_issuer=settings.auth_jwt_issuer,
        jwt_audience=settings.auth_jwt_audience,
        revocation_store=revocation_store,
    )
    return mcp_verifier, a2a_verifier, effective_require_auth


def _build_oauth_metadata(
    settings: HuntlineSettings, *, require_auth: bool
) -> OAuthProtectedResourceMetadata | None:
    if not (require_auth and settings.auth_jwt_issuer):
        return None
    return OAuthProtectedResourceMetadata(
        resource=settings.resolved_base_url().rstrip("/"),
        authorization_servers=[settings.auth_jwt_issuer],
    )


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
    for idx, json_url in enumerate(settings.json_feeds, start=1):
        connectors.append(
            JSONAPIConnector(
                source_id=f"env-json-{idx}",
                feed_url=json_url,
                transport=http_transport,
            )
        )
    if settings.github_repos:
        connectors.append(
            GitHubIssuesConnector(
                source_id="env-github-issues",
                repos=settings.github_repos,
                token=settings.github_token,
                transport=http_transport,
            )
        )
    if settings.a2a_cards:
        trusted_pem = _read_optional_pem(settings.trust_public_key_path)
        trust_keys: list[PublicKeyInput] = [trusted_pem] if trusted_pem else []
        connectors.append(
            A2ARegistryConnector(
                source_id="env-a2a-registry",
                card_urls=settings.a2a_cards,
                transport=http_transport,
                trust_public_keys=trust_keys,
            )
        )
    return connectors


async def _run_watch_poll_iteration(service: HuntlineService, store: object | None = None) -> bool:
    lease_fn = getattr(store, "scheduler_lease", None)
    if callable(lease_fn):
        with lease_fn() as acquired:
            if not acquired:
                return False
            await service.sync_sources()
            await service.run_watches_once()
            return True
    await service.sync_sources()
    await service.run_watches_once()
    return True


async def _run_watch_scheduler(
    service: HuntlineService,
    interval_seconds: int,
    store: object | None = None,
) -> None:
    while True:
        try:
            await _run_watch_poll_iteration(service, store)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Background watch poll iteration failed: %s", exc)
        await asyncio.sleep(interval_seconds)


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
    webhook_hmac_secret: str | None = None,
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
    revocation_store: RevocationStore | None = None,
    oauth_metadata: OAuthProtectedResourceMetadata | None = None,
    watch_poll_seconds: int = 0,
    db_pool_min_size: int = 1,
    db_pool_max_size: int = 10,
) -> FastAPI:
    """Create a standalone Huntline OSS dual-protocol (MCP + A2A) FastAPI app."""
    dsn = database_url if database_url is not None else db_path
    container = build_container(
        db_path=db_path,
        database_url=database_url,
        connectors=connectors,
        http_transport=http_transport,
        webhook_dispatcher=webhook_dispatcher,
        webhook_hmac_secret=webhook_hmac_secret,
        revocation_store=revocation_store,
        db_pool_min_size=db_pool_min_size,
        db_pool_max_size=db_pool_max_size,
    )

    mcp = DualTransportMCPServer(
        "huntline-oss",
        instructions="Huntline OSS local discovery, qualification radar, and verification.",
        token_verifier=mcp_token_verifier,
        require_auth=require_auth,
        oauth_metadata=oauth_metadata,
        protected_paths=("/mcp", "/oss"),
    )
    register_mcp_tools(
        mcp,
        container.service,
        default_limit=default_limit,
        default_agent_id=default_agent_id,
        default_org_id=default_org_id,
    )

    a2a_dispatcher = webhook_dispatcher or WebhookDispatcher(
        hmac_secret=webhook_hmac_secret, transport=http_transport
    )
    a2a = A2AServer(
        name="Huntline OSS",
        description="Opportunity discovery, filtering, and fit-scoring over local sources.",
        url=f"{base_url.rstrip('/')}/a2a",
        version=__version__,
        auth_schemes=["bearer", "x402"],
        store=container.a2a_store,
        webhook_dispatcher=a2a_dispatcher,
        auth_verifier=a2a_auth_verifier,
        require_auth=require_auth,
    )
    register_a2a_skills(a2a, container.service, default_limit=default_limit)

    oss_router = build_oss_router(
        container.service, revocation_store=container.revocation_store
    )
    app = create_dual_protocol_app(
        title="Huntline OSS",
        version=__version__,
        mcp_server=mcp,
        a2a_router=a2a.create_router(),
        extra_routers=[oss_router],
        oauth_metadata=oauth_metadata,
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
            poll_task: asyncio.Task[None] | None = None
            if watch_poll_seconds > 0:
                poll_task = asyncio.create_task(
                    _run_watch_scheduler(container.service, watch_poll_seconds, container.store)
                )
            try:
                yield
            finally:
                if poll_task is not None:
                    poll_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await poll_task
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
    app.state.revocation_store = container.revocation_store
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
    settings.validate_runtime_security()
    dsn = settings.resolved_database_dsn()
    if not is_postgres_dsn(dsn):
        ensure_parent_dir(normalize_sqlite_path(dsn))
    connectors = _connectors_from_settings(settings, http_transport=http_transport)
    revocation_store = create_revocation_store(dsn)
    mcp_verifier, a2a_verifier, require_auth = _build_env_verifiers(
        settings, revocation_store=revocation_store
    )
    oauth_metadata = _build_oauth_metadata(settings, require_auth=require_auth)
    app = create_app(
        base_url=settings.resolved_base_url(),
        db_path=dsn,
        database_url=settings.database_url,
        connectors=connectors,
        http_transport=http_transport,
        webhook_hmac_secret=settings.webhook_hmac_secret,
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
        revocation_store=revocation_store,
        oauth_metadata=oauth_metadata,
        watch_poll_seconds=settings.watch_poll_seconds,
        db_pool_min_size=settings.db_pool_min_size,
        db_pool_max_size=settings.db_pool_max_size,
    )
    app.state.settings = settings
    return app


def create_app_from_runtime_env() -> FastAPI:
    """Zero-argument FastAPI factory entrypoint for multi-worker Uvicorn processes."""
    return create_app_from_env(os.environ.get("AGENT_SUITE_ENV_FILE", ".env"))
