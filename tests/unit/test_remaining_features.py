"""Unit/integration tests for remaining Huntline spec features."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from core_auth import MLDSAKeyPair, TrustAttestationPayload, sign_attestation

from huntline import (
    A2ARegistryConnector,
    GitHubIssuesConnector,
    JSONAPIConnector,
    OpportunityDomain,
    SearchCriteria,
    create_app,
    create_app_from_env,
)

_MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}


async def test_huntline_github_json_and_a2a_trust_verification() -> None:
    keys = MLDSAKeyPair.generate()
    now = datetime.now(UTC)
    valid_badge = sign_attestation(
        TrustAttestationPayload(
            attestation_id="att-hl-1",
            agent_id="certified-agent",
            agent_card_hash="hash-1",
            suite_id="safe-spend-v1",
            level="verified-spend-v1",
            score=98.0,
            issued_at=now,
            expires_at=now + timedelta(days=7),
        ),
        keys,
    )

    def mock_http(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.github.com/repos/org/repo/issues" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "title": "Add async driver",
                        "html_url": "https://github.com/org/repo/issues/1",
                        "labels": [{"name": "bounty"}, {"name": "python"}],
                        "created_at": "2026-12-01T10:00:00Z",
                    },
                    {
                        "title": "PR should be ignored",
                        "html_url": "https://github.com/org/repo/pull/2",
                        "pull_request": {},
                    },
                ],
            )
        if "feeds.example.com/opps.json" in url:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "title": "AI Security Audit",
                            "url": "https://rfp.example.com/1",
                            "entity": "Acme",
                            "region": "BR",
                            "language": "pt-BR",
                            "stack": ["python", "a2a"],
                            "value": 5000,
                        }
                    ]
                },
            )
        if "good-agent.example.com" in url:
            return httpx.Response(
                200,
                json={
                    "name": "Trusted Agent",
                    "url": "https://good-agent.example.com/a2a",
                    "skills": [{"id": "audit"}],
                    "trust_attestation": valid_badge,
                },
            )
        if "forged-agent.example.com" in url:
            return httpx.Response(
                200,
                json={
                    "name": "Forged Agent",
                    "url": "https://forged-agent.example.com/a2a",
                    "skills": [{"id": "audit"}],
                    "trust_attestation": "forged.jwt.token",
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(mock_http)
    gh = GitHubIssuesConnector(
        source_id="gh-src",
        repos=["org/repo"],
        domain=OpportunityDomain.JOBS,
        transport=transport,
    )
    gh_items = await gh.fetch()
    assert len(gh_items) == 1
    assert gh_items[0].stack == ["bounty", "python"]
    assert gh_items[0].entity == "org/repo"

    js = JSONAPIConnector(
        source_id="json-src",
        feed_url="https://feeds.example.com/opps.json",
        transport=transport,
    )
    js_items = await js.fetch()
    assert len(js_items) == 1
    assert js_items[0].value == 5000.0
    assert js_items[0].region == "BR"

    reg = A2ARegistryConnector(
        source_id="a2a-reg",
        card_urls=[
            "https://good-agent.example.com/.well-known/agent-card.json",
            "https://forged-agent.example.com/.well-known/agent-card.json",
        ],
        transport=transport,
        trust_public_keys=[keys.public_pem()],
    )
    reg_items = await reg.fetch()
    by_title = {item.title: item for item in reg_items}
    assert by_title["Trusted Agent"].trust_attestation == valid_badge
    assert by_title["Forged Agent"].trust_attestation is None


async def test_huntline_watch_lifecycle_rest_mcp_and_scheduler(tmp_path: Path) -> None:
    def mock_http(request: httpx.Request) -> httpx.Response:
        if "feeds.example.com/opps.json" in str(request.url):
            return httpx.Response(
                200,
                json=[{"title": "Cloud Grant", "url": "https://grants.example.com/1"}],
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(mock_http)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                f"HUNTLINE_DB_PATH={tmp_path / 'hl.db'}",
                "HUNTLINE_JSON_FEEDS=https://feeds.example.com/opps.json",
                "HUNTLINE_WATCH_POLL_SECONDS=1",
            ]
        ),
        encoding="utf-8",
    )

    app = create_app_from_env(env_file, http_transport=transport)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
    ):
        # Allow background scheduler 1 quick sync tick
        await asyncio.sleep(0.05)

        opps_resp = await client.get("/oss/opportunities?domain=b2b_leads")
        assert opps_resp.status_code == 200
        assert len(opps_resp.json()) >= 1

        watch = app.state.service.create_watch(
            criteria=SearchCriteria(domain=OpportunityDomain.B2B_LEADS),
            callback_url="https://hooks.example.com/cb",
        )

        mcp_list = await client.post(
            "/mcp",
            headers=_MCP_HEADERS,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "huntline_list_watches", "arguments": {"status": "active"}},
            },
        )
        assert mcp_list.status_code == 200
        assert len(mcp_list.json()["result"]["structuredContent"]["result"]) == 1

        patch_resp = await client.patch(
            f"/oss/watches/{watch.id}", json={"status": "paused"}
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["status"] == "paused"

        mcp_cancel = await client.post(
            "/mcp",
            headers=_MCP_HEADERS,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "huntline_update_watch_status",
                    "arguments": {"watch_id": watch.id, "status": "cancelled"},
                },
            },
        )
        assert mcp_cancel.status_code == 200

        rest_watches = await client.get("/oss/watches?status=cancelled")
        assert rest_watches.status_code == 200
        assert len(rest_watches.json()) == 1
        assert app.state.service.list_watches(status="active") == []

    # Standalone app smoke check
    simple = create_app()
    await simple.state.container.aclose()
