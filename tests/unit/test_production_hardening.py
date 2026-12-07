"""Production hardening tests for Huntline: auth, A2A persistence, /ready, /metrics, x402."""

from __future__ import annotations

from pathlib import Path

import httpx
from core_auth import MLDSAKeyPair, sign_jwt
from core_x402 import HTTPFacilitatorClient, SQLiteX402ReplayStore

from huntline import HuntlineSettings, create_app_from_env

_MCP_LIST_BODY = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
_MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}


async def test_huntline_production_hardening_auth_persistence_ops_and_x402(tmp_path: Path) -> None:
    keys = MLDSAKeyPair.generate()
    pub_pem = tmp_path / "auth.pub.pem"
    pub_pem.write_text(keys.public_pem(), encoding="utf-8")

    db_path = tmp_path / "huntline_hardened.db"
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "AGENT_SUITE_AGENT_ID=huntline-ops",
                f"HUNTLINE_DB_PATH={db_path}",
                "HUNTLINE_REQUIRE_AUTH=true",
                "HUNTLINE_AUTH_API_KEYS=hl-ops-secret",
                f"HUNTLINE_AUTH_JWT_PUBLIC_KEY_PATH={pub_pem}",
                "HUNTLINE_CORS_ORIGINS=https://radar.example.com",
                "HUNTLINE_RATE_LIMIT_RPM=4",
                "X402_PAY_TO=treasury-wallet",
                "X402_SEARCH_PRICE_MICROS=1000",
                "X402_FACILITATOR_URL=https://facilitator.example.local",
                "X402_FACILITATOR_API_KEY=fac-key-1",
            ]
        ),
        encoding="utf-8",
    )

    settings = HuntlineSettings.from_env(env_file)
    assert settings.x402_facilitator_url == "https://facilitator.example.local"
    assert settings.auth_api_keys == ["hl-ops-secret"]

    jwt_tok = sign_jwt({"agent_id": "scout-agent"}, keys, subject="scout-agent")

    app1 = create_app_from_env(env_file)
    assert isinstance(app1.state.container.x402_replay_store, SQLiteX402ReplayStore)
    assert any(
        isinstance(getattr(m, "kwargs", {}).get("verifier"), HTTPFacilitatorClient)
        for m in app1.user_middleware
    )

    async with (
        app1.router.lifespan_context(app1),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app1), base_url="http://testserver"
        ) as client1,
    ):
        ready_resp = await client1.get("/ready")
        assert ready_resp.status_code == 200
        assert ready_resp.json()["checks"] == {"database": "ok"}

        mcp_no_auth = await client1.post("/mcp", headers=_MCP_HEADERS, json=_MCP_LIST_BODY)
        assert mcp_no_auth.status_code == 401
        assert (await client1.post("/oss/sync")).status_code == 401

        sync_ok = await client1.post(
            "/oss/sync",
            headers={"X-API-Key": "hl-ops-secret", "Origin": "https://radar.example.com"},
        )
        assert sync_ok.status_code == 200
        assert sync_ok.headers["access-control-allow-origin"] == "https://radar.example.com"

        metrics_resp = await client1.get("/metrics")
        assert metrics_resp.status_code == 200
        assert "agent_suite_http_requests_total" in metrics_resp.text

    # Separate non-x402 env against the same SQLite DB confirms A2A persistence & auth on A2A
    env_a2a = tmp_path / ".env.a2a"
    env_a2a.write_text(
        "\n".join(
            [
                f"HUNTLINE_DB_PATH={db_path}",
                "HUNTLINE_REQUIRE_AUTH=true",
                "HUNTLINE_AUTH_API_KEYS=hl-ops-secret",
                f"HUNTLINE_AUTH_JWT_PUBLIC_KEY_PATH={pub_pem}",
                "HUNTLINE_RATE_LIMIT_RPM=4",
            ]
        ),
        encoding="utf-8",
    )
    app_a = create_app_from_env(env_a2a)
    async with (
        app_a.router.lifespan_context(app_a),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_a), base_url="http://testserver"
        ) as client_a,
    ):
        assert (
            await client_a.post(
                "/a2a/tasks",
                json={"caller_agent_id": "scout-agent", "skill_id": "huntline-search"},
            )
        ).status_code == 401
        created = await client_a.post(
            "/a2a/tasks",
            headers={"Authorization": f"Bearer {jwt_tok}"},
            json={"caller_agent_id": "scout-agent", "skill_id": "huntline-search"},
        )
        assert created.status_code == 200
        task_id = created.json()["task_id"]

    app_b = create_app_from_env(env_a2a)
    async with (
        app_b.router.lifespan_context(app_b),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b), base_url="http://testserver"
        ) as client_b,
    ):
        fetched = await client_b.get(
            f"/a2a/tasks/{task_id}",
            headers={"Authorization": f"Bearer {jwt_tok}"},
        )
        assert fetched.status_code == 200
        assert fetched.json()["task_id"] == task_id

        statuses = [
            (
                await client_b.post(
                    "/mcp",
                    headers={**_MCP_HEADERS, "Authorization": f"Bearer {jwt_tok}"},
                    json=_MCP_LIST_BODY,
                )
            ).status_code
            for _ in range(5)
        ]
        assert 429 in statuses


async def test_huntline_oauth_revocation_and_cli_workers(tmp_path: Path) -> None:
    from huntline.interfaces.cli import build_parser

    keys = MLDSAKeyPair.generate()
    pub_pem = tmp_path / "pub.pem"
    pub_pem.write_text(keys.public_pem(), encoding="utf-8")

    db_path = tmp_path / "huntline_rev.db"
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                f"HUNTLINE_DB_PATH={db_path}",
                "HUNTLINE_REQUIRE_AUTH=true",
                "HUNTLINE_AUTH_API_KEYS=hl-admin",
                f"HUNTLINE_AUTH_JWT_PUBLIC_KEY_PATH={pub_pem}",
                "HUNTLINE_AUTH_JWT_ISSUER=https://auth.huntline.local",
                "HUNTLINE_WEBHOOK_HMAC_SECRET=hl-hook-sec",
                "HUNTLINE_WORKERS=3",
            ]
        ),
        encoding="utf-8",
    )

    settings = HuntlineSettings.from_env(env_file)
    assert settings.workers == 3
    assert settings.webhook_hmac_secret == "hl-hook-sec"
    assert build_parser().parse_args(["--workers", "2"]).workers == 2

    jwt_tok = sign_jwt(
        {"agent_id": "hl-rev-agent", "jti": "jti-hl-1"},
        keys,
        issuer="https://auth.huntline.local",
        subject="hl-rev-agent",
    )

    app = create_app_from_env(env_file)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
    ):
        oauth_meta = await client.get("/.well-known/oauth-protected-resource")
        assert oauth_meta.status_code == 200
        assert oauth_meta.json()["authorization_servers"] == ["https://auth.huntline.local"]

        assert (
            await client.post(
                "/mcp",
                headers={**_MCP_HEADERS, "Authorization": f"Bearer {jwt_tok}"},
                json=_MCP_LIST_BODY,
            )
        ).status_code == 200

        rev_resp = await client.post(
            "/oss/revocations",
            headers={"X-API-Key": "hl-admin"},
            json={"item_id": "jti-hl-1", "reason": "rotated"},
        )
        assert rev_resp.status_code == 200

        listed = await client.get("/oss/revocations", headers={"X-API-Key": "hl-admin"})
        assert listed.status_code == 200
        assert "jti-hl-1" in listed.json()["revoked_ids"]

        assert (
            await client.post(
                "/mcp",
                headers={**_MCP_HEADERS, "Authorization": f"Bearer {jwt_tok}"},
                json=_MCP_LIST_BODY,
            )
        ).status_code == 401
        assert (
            await client.post(
                "/a2a/tasks",
                headers={"Authorization": f"Bearer {jwt_tok}"},
                json={"caller_agent_id": "hl-rev-agent", "skill_id": "huntline-search"},
            )
        ).status_code == 401
