"""Tests for agent-suite-huntline-oss."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from core_a2a import WebhookDispatcher

from huntline import (
    A2ARegistryConnector,
    OpportunityDomain,
    RawOpportunity,
    RSSFeedConnector,
    StaticListConnector,
    create_app,
)

RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>B2B Tenders</title>
    <item>
      <title>AI Procurement Platform</title>
      <link>https://tenders.example.com/101</link>
      <pubDate>Sat, 05 Dec 2026 10:00:00 GMT</pubDate>
      <category>python</category>
      <category>mcp</category>
    </item>
    <item>
      <title>AI Procurement Platform</title>
      <link>https://tenders.example.com/101</link>
      <pubDate>Sat, 05 Dec 2026 10:00:00 GMT</pubDate>
      <category>python</category>
    </item>
  </channel>
</rss>
"""


async def test_huntline_oss_connectors_pipeline_watches_and_verification() -> None:
    webhook_payloads: list[dict[str, Any]] = []

    def mock_http(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://feeds.example.local/rss.xml":
            return httpx.Response(200, text=RSS_XML)
        if url == "https://agent1.example.local/.well-known/agent-card.json":
            return httpx.Response(
                200,
                json={
                    "name": "Certified Agent",
                    "url": "https://agent1.example.local/a2a",
                    "authentication": {"schemes": ["bearer", "x402"]},
                    "skills": [{"id": "spend", "name": "Spend", "description": "Spend"}],
                    "trust_attestation": "eyJ.mock.badge",
                },
            )
        if url == "https://agent2.example.local/.well-known/agent-card.json":
            return httpx.Response(
                200,
                json={
                    "name": "Uncertified Agent",
                    "url": "https://agent2.example.local/a2a",
                    "authentication": {"schemes": ["bearer"]},
                    "skills": [{"id": "spend", "name": "Spend", "description": "Spend"}],
                },
            )
        if url == "https://tenders.example.com/101":
            return httpx.Response(200, text="active tender")
        if url == "https://expired.example.com/closed":
            return httpx.Response(404, text="not found")
        return httpx.Response(404)

    def mock_webhook(request: httpx.Request) -> httpx.Response:
        webhook_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"received": True})

    transport = httpx.MockTransport(mock_http)
    dispatcher = WebhookDispatcher(transport=httpx.MockTransport(mock_webhook))

    expired_item = RawOpportunity(
        domain=OpportunityDomain.JOBS,
        title="Expired Job",
        entity="Expired Corp",
        source_url="https://expired.example.com/closed",
        deadline_at=datetime.now(UTC) - timedelta(days=1),
    )

    connectors = [
        RSSFeedConnector(
            source_id="rss-1",
            feed_url="https://feeds.example.local/rss.xml",
            domain=OpportunityDomain.TENDERS,
            region="BR",
            language="pt",
            transport=transport,
        ),
        A2ARegistryConnector(
            source_id="a2a-reg",
            card_urls=[
                "https://agent1.example.local/.well-known/agent-card.json",
                "https://agent2.example.local/.well-known/agent-card.json",
            ],
            region="BR",
            language="pt",
            transport=transport,
        ),
        StaticListConnector("static-jobs", [expired_item]),
    ]

    app = create_app(
        connectors=connectors,
        http_transport=transport,
        webhook_dispatcher=dispatcher,
    )

    mcp_headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
    ):
        # 1. Sync deduplicates duplicate RSS items (2 items -> 1) + 2 A2A + 1 static = 4
        sync_resp = await client.post("/oss/sync")
        assert sync_resp.status_code == 200
        assert sync_resp.json()["ingested"] == 4

        # 2. MCP huntline_search ranks certified A2A agent above uncertified
        search_resp = await client.post(
            "/mcp",
            headers=mcp_headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "huntline_search",
                    "arguments": {
                        "domain": "a2a_agents",
                        "region": "BR",
                        "prefer_certified": True,
                    },
                },
            },
        )
        assert search_resp.status_code == 200
        items = search_resp.json()["result"]["structuredContent"]["result"]
        assert len(items) == 2
        assert items[0]["title"] == "Certified Agent"
        assert items[0]["certified"] is True
        assert items[0]["fit_score"] > items[1]["fit_score"]

        # 3. Create watch via A2A and trigger run_watches_once -> webhook fires once
        watch_task = (
            await client.post(
                "/a2a/tasks",
                json={
                    "caller_agent_id": "buyer-agent",
                    "skill_id": "huntline-create-watch",
                    "input": {
                        "criteria": {
                            "domain": "tenders",
                            "region": "BR",
                            "stack": ["python"],
                        },
                        "min_score": 60,
                        "callback_url": "https://hooks.buyer.local/huntline",
                    },
                },
            )
        ).json()
        assert watch_task["state"] == "completed"

        run1 = (await client.post("/oss/watches/run")).json()
        assert len(run1) == 1
        assert run1[0]["delivered"] is True
        assert len(webhook_payloads) == 1

        # Second run deduplicates already-sent opportunity
        run2 = (await client.post("/oss/watches/run")).json()
        assert run2 == []

        # 4. Real-time target verification (active vs 404/expired)
        ok_verify = (
            await client.post(
                "/a2a/tasks",
                json={
                    "caller_agent_id": "buyer-agent",
                    "skill_id": "huntline-verify-target",
                    "input": {"target": "https://tenders.example.com/101"},
                },
            )
        ).json()["output"]
        assert ok_verify["active"] is True
        assert ok_verify["status_code"] == 200

        bad_verify = (
            await client.post(
                "/a2a/tasks",
                json={
                    "caller_agent_id": "buyer-agent",
                    "skill_id": "huntline-verify-target",
                    "input": {"target": "https://expired.example.com/closed"},
                },
            )
        ).json()["output"]
        assert bad_verify["active"] is False
        assert bad_verify["within_deadline"] is False

        # 5. Unsafe URL scheme and XML DTD entities are rejected
        scheme_verify = (
            await client.post(
                "/a2a/tasks",
                json={
                    "caller_agent_id": "buyer-agent",
                    "skill_id": "huntline-verify-target",
                    "input": {"target": "file:///etc/passwd"},
                },
            )
        ).json()["output"]
        assert scheme_verify["active"] is False
        assert "Unsupported target URL" in scheme_verify["reason"]

        import pytest

        dtd_transport = httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                text='<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "bad">]><rss></rss>',
            )
        )
        dtd_conn = RSSFeedConnector(
            source_id="dtd",
            feed_url="https://feeds.example.local/dtd.xml",
            transport=dtd_transport,
        )
        with pytest.raises(ValueError, match="DTD/ENTITY"):
            await dtd_conn.fetch()
