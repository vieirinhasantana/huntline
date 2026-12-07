"""Pure domain unit tests for Huntline qualification pipeline and SSRF URL policy."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from huntline.domain import (
    OpportunityDomain,
    RawOpportunity,
    SearchCriteria,
    canonical_opportunity_hash,
    check_target_url_safety,
    qualify_opportunities,
)


def test_pipeline_deduplicates_filters_and_scores() -> None:
    now = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
    items = [
        RawOpportunity(
            id="opp-1",
            domain=OpportunityDomain.TENDERS,
            title="AI Cloud Tender",
            entity="GovOrg",
            source_url="https://tenders.example.com/1",
            region="BR",
            stack=["python", "mcp"],
            value=50_000.0,
            signals=["verified_budget", "direct_rfi"],
            trust_attestation="badge-jwt",
            published_at=now - timedelta(hours=2),
        ),
        # Canonical duplicate same URL + entity + day
        RawOpportunity(
            id="opp-1-dup",
            domain=OpportunityDomain.TENDERS,
            title="AI Cloud Tender",
            entity="govorg",
            source_url="https://tenders.example.com/1 ",
            region="BR",
            stack=["python"],
            published_at=now - timedelta(hours=1),
        ),
        # Wrong region -> filtered out
        RawOpportunity(
            id="opp-2",
            domain=OpportunityDomain.TENDERS,
            title="US Tender",
            entity="USOrg",
            source_url="https://tenders.example.com/2",
            region="US",
            stack=["python", "mcp"],
            published_at=now,
        ),
    ]
    assert canonical_opportunity_hash(
        items[0].source_url, items[0].entity, items[0].published_at
    ) == canonical_opportunity_hash(
        items[1].source_url, items[1].entity, items[1].published_at
    )

    criteria = SearchCriteria(
        domain=OpportunityDomain.TENDERS,
        region="BR",
        stack=["python"],
        prefer_certified=True,
    )
    results = qualify_opportunities(items, criteria, now=now)
    assert len(results) == 1
    assert results[0].id == "opp-1"
    assert results[0].fit_score == 90
    assert results[0].certified is True


def test_target_url_ssrf_safety_policy() -> None:
    assert check_target_url_safety("https://api.example.com/card.json") is None
    assert "Unsupported target URL" in (check_target_url_safety("file:///etc/passwd") or "")
    assert "Private target host" in (check_target_url_safety("http://localhost:8000") or "")
    assert "Private/reserved target IP" in (
        check_target_url_safety("http://169.254.169.254/latest") or ""
    )
    assert (
        check_target_url_safety("http://127.0.0.1:8000/test", allow_private_hosts=True) is None
    )



async def test_huntline_concurrent_connectors_and_a2a_registry() -> None:
    import asyncio
    import time

    import httpx

    from huntline.application.service import HuntlineService
    from huntline.domain.entities import RawOpportunity
    from huntline.infrastructure.connectors.a2a_registry_connector import A2ARegistryConnector
    from huntline.infrastructure.persistence.sqlite_store import HuntlineStore

    class _SlowConnector:
        def __init__(self, idx: int) -> None:
            self.source_id = f"slow-{idx}"
            self.source_type = "mock"
            self._idx = idx

        async def fetch(self) -> list[RawOpportunity]:
            await asyncio.sleep(0.08)
            return [
                RawOpportunity(
                    source_id=self.source_id,
                    domain=OpportunityDomain.TENDERS,
                    title=f"Tender {self._idx}",
                    entity=f"Entity {self._idx}",
                    source_url=f"https://tenders.example.com/{self._idx}",
                )
            ]

    store = HuntlineStore(":memory:")
    svc = HuntlineService(
        store=store,
        connectors=[_SlowConnector(i) for i in range(4)],  # type: ignore[list-item]
    )
    t0 = time.monotonic()
    ingested = await svc.sync_sources()
    elapsed = time.monotonic() - t0
    assert ingested == 4
    # 4 x 0.08s serial would take >= 0.32s; concurrent sync finishes in ~0.08-0.12s
    assert elapsed < 0.22
    store.close()

    # Concurrent A2ARegistryConnector across multiple Agent Cards
    def handler(request: httpx.Request) -> httpx.Response:
        slug = request.url.path.strip("/")
        return httpx.Response(
            200,
            json={
                "name": f"Agent-{slug}",
                "url": str(request.url),
                "skills": [{"id": f"skill-{slug}"}],
                "authentication": {"schemes": ["bearer"]},
            },
        )

    reg = A2ARegistryConnector(
        source_id="reg-1",
        card_urls=[f"https://agents.example.com/a{i}" for i in range(4)],
        transport=httpx.MockTransport(handler),
    )
    items = await reg.fetch()
    assert [item.title for item in items] == [f"Agent-a{i}" for i in range(4)]



async def test_huntline_partial_failure_resilience_in_discovery_and_watches() -> None:
    import httpx
    from core_a2a import WebhookDispatcher

    from huntline.application.service import HuntlineService
    from huntline.domain.entities import RawOpportunity
    from huntline.infrastructure.connectors.a2a_registry_connector import A2ARegistryConnector
    from huntline.infrastructure.gateways.webhook_alert_dispatcher import A2AWebhookAlertDispatcher
    from huntline.infrastructure.persistence.sqlite_store import HuntlineStore

    class _GoodConnector:
        source_id = "good-src"
        source_type = "mock"

        async def fetch(self) -> list[RawOpportunity]:
            return [
                RawOpportunity(
                    id="opp-ok",
                    source_id=self.source_id,
                    domain=OpportunityDomain.TENDERS,
                    title="Healthy Tender",
                    entity="Gov",
                    source_url="https://healthy.example.com/1",
                )
            ]

    class _BrokenConnector:
        source_id = "broken-src"
        source_type = "mock"

        async def fetch(self) -> list[RawOpportunity]:
            raise RuntimeError("upstream 503")

    store = HuntlineStore(":memory:")
    delivered_urls: list[str] = []

    class _FlakyDispatcher(A2AWebhookAlertDispatcher):
        async def notify_watch_matches(self, **kwargs: object) -> bool:
            watch = kwargs["watch"]
            assert hasattr(watch, "callback_url")
            if "broken" in str(watch.callback_url):
                raise RuntimeError("webhook socket error")
            delivered_urls.append(str(watch.callback_url))
            return True

    svc = HuntlineService(
        store=store,
        connectors=[_GoodConnector(), _BrokenConnector()],  # type: ignore[list-item]
        alert_dispatcher=_FlakyDispatcher(WebhookDispatcher()),
    )
    # 1 broken connector must NOT abort healthy connector ingestion
    assert await svc.sync_sources() == 1

    crit = SearchCriteria(domain=OpportunityDomain.TENDERS)
    svc.create_watch(criteria=crit, min_score=0, callback_url="https://ok.example.com/hook")
    svc.create_watch(criteria=crit, min_score=0, callback_url="https://broken.example.com/hook")

    deliveries = await svc.run_watches_once()
    assert len(deliveries) == 2
    assert delivered_urls == ["https://ok.example.com/hook"]
    # Second run must NOT re-deliver the healthy watch whose delivery succeeded
    deliveries2 = await svc.run_watches_once()
    assert delivered_urls == ["https://ok.example.com/hook"]
    assert all(not d.delivered for d in deliveries2)
    store.close()

    # Partial failure in A2ARegistryConnector keeps valid cards
    def reg_handler(request: httpx.Request) -> httpx.Response:
        if "bad" in str(request.url):
            return httpx.Response(503)
        return httpx.Response(200, json={"name": "GoodAgent", "skills": [{"id": "s1"}]})

    reg = A2ARegistryConnector(
        source_id="reg-resilient",
        card_urls=["https://good.example.com/card.json", "https://bad.example.com/card.json"],
        transport=httpx.MockTransport(reg_handler),
    )
    cards = await reg.fetch()
    assert len(cards) == 1
    assert cards[0].title == "GoodAgent"
