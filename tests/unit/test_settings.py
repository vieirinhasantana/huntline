"""Unit tests for Huntline .env settings and runtime bootstrap wiring."""

from __future__ import annotations

from pathlib import Path

import httpx
from core_x402 import InMemoryFacilitator, X402Client

from huntline import HuntlineSettings, OpportunityDomain, RawOpportunity, create_app_from_env


async def test_huntline_settings_wiring_limit_connectors_and_x402(tmp_path: Path) -> None:
    def mock_http(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://feeds.example.local/jobs.xml":
            return httpx.Response(
                200,
                text=(
                    '<?xml version="1.0"?><rss version="2.0"><channel>'
                    "<item><title>AI Engineer</title>"
                    "<link>https://jobs.example.com/1</link></item>"
                    "</channel></rss>"
                ),
            )
        if url == "https://agent.example.local/.well-known/agent-card.json":
            return httpx.Response(
                200,
                json={"name": "Catalog Agent", "skills": [{"id": "s1"}]},
            )
        return httpx.Response(404)

    db_path = tmp_path / "data" / "huntline.db"
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "AGENT_SUITE_AGENT_ID=env-hunter",
                "AGENT_SUITE_ORG_ID=env-org",
                "HUNTLINE_HOST=0.0.0.0",
                "HUNTLINE_PORT=8202",
                f"HUNTLINE_DB_PATH={db_path}",
                "HUNTLINE_DEFAULT_LIMIT=2",
                "HUNTLINE_RSS_FEEDS=https://feeds.example.local/jobs.xml",
                "HUNTLINE_A2A_CARDS=https://agent.example.local/.well-known/agent-card.json",
                "X402_NETWORK=base-sepolia",
                "X402_ASSET=USDC",
                "X402_PAY_TO=huntline-treasury",
                "X402_SEARCH_PRICE_MICROS=25000",
            ]
        ),
        encoding="utf-8",
    )

    settings = HuntlineSettings.from_env(env_file, environ={"HUNTLINE_PORT": "8302"})
    assert settings.port == 8302
    assert settings.default_limit == 2
    assert settings.rss_feeds == ["https://feeds.example.local/jobs.xml"]
    assert settings.a2a_cards == ["https://agent.example.local/.well-known/agent-card.json"]

    app = create_app_from_env(env_file, http_transport=httpx.MockTransport(mock_http))
    assert app.state.settings.agent_id == "env-hunter"
    assert db_path.parent.is_dir()

    # Seed 5 B2B_LEADS so default_limit=2 is visibly enforced when limit is omitted
    for idx in range(5):
        app.state.store.upsert_opportunity(
            RawOpportunity(
                id=f"opp-{idx}",
                domain=OpportunityDomain.B2B_LEADS,
                title=f"Lead {idx}",
                entity=f"Corp {idx}",
                source_url=f"https://leads.example.com/{idx}",
            )
        )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
        X402Client(
            settler=InMemoryFacilitator(payer_address="buyer-wallet"),
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as x402_client,
    ):
        mcp_resp = await client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "huntline_search",
                    "arguments": {"domain": "b2b_leads"},
                },
            },
        )
        assert mcp_resp.status_code == 200
        assert len(mcp_resp.json()["result"]["structuredContent"]["result"]) == 2

        watch_resp = await client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "huntline_create_watch",
                    "arguments": {
                        "domain": "b2b_leads",
                        "callback_url": "https://hooks.example.com/watch",
                    },
                },
            },
        )
        assert watch_resp.status_code == 200
        watches = app.state.store.list_active_watches()
        assert watches[0].agent_id == "env-hunter"
        assert watches[0].org_id == "env-org"

        # /a2a/tasks requires x402 payment when X402_PAY_TO + X402_SEARCH_PRICE_MICROS are set
        unpaid = await client.post(
            "/a2a/tasks",
            json={
                "caller_agent_id": "buyer",
                "skill_id": "huntline-search",
                "input": {"domain": "b2b_leads"},
            },
        )
        assert unpaid.status_code == 402

        paid = await x402_client.post(
            "/a2a/tasks",
            json={
                "caller_agent_id": "buyer",
                "skill_id": "huntline-search",
                "input": {"domain": "b2b_leads"},
            },
        )
        assert paid.paid is True
        assert paid.response.status_code == 200
        assert len(paid.response.json()["output"]["items"]) == 2
