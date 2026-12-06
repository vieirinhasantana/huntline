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
