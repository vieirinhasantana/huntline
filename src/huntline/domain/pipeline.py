"""Canonical deduplication, deterministic hard filters, and fit-score qualification."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime

from huntline.domain.entities import QualifiedOpportunity, RawOpportunity, SearchCriteria


def canonical_opportunity_hash(
    source_url: str, entity: str, published_at: datetime | None
) -> str:
    """Compute canonical deduplication hash from URL, entity, and UTC calendar date."""
    day = published_at.astimezone(UTC).strftime("%Y-%m-%d") if published_at else "undated"
    norm = f"{source_url.strip().lower()}|{entity.strip().lower()}|{day}"
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def _within_deadlines(
    item: RawOpportunity, criteria: SearchCriteria, now_dt: datetime
) -> bool:
    if item.expires_at is not None and item.expires_at <= now_dt:
        return False
    if item.deadline_at is None:
        return True
    if item.deadline_at <= now_dt:
        return False
    return not (
        criteria.deadline_after is not None and item.deadline_at <= criteria.deadline_after
    )


def _matches_value_bounds(item: RawOpportunity, criteria: SearchCriteria) -> bool:
    if criteria.min_value is not None and (item.value is None or item.value < criteria.min_value):
        return False
    return not (
        criteria.max_value is not None and (item.value is None or item.value > criteria.max_value)
    )


def _matches_hard_filters(
    item: RawOpportunity,
    criteria: SearchCriteria,
    req_stack: set[str],
    now_dt: datetime,
) -> bool:
    if item.domain != criteria.domain or not _within_deadlines(item, criteria, now_dt):
        return False
    if criteria.region and (not item.region or item.region.lower() != criteria.region.lower()):
        return False
    if criteria.language and (
        not item.language or item.language.lower() != criteria.language.lower()
    ):
        return False
    if not _matches_value_bounds(item, criteria):
        return False
    item_stack = {s.strip().lower() for s in item.stack}
    return not (req_stack and not req_stack.issubset(item_stack))


def _compute_fit_score(
    item: RawOpportunity, criteria: SearchCriteria, now_dt: datetime
) -> tuple[int, bool]:
    score = 50 + min(30, len(item.signals) * 10)
    age_hours = max(0.0, (now_dt - item.published_at).total_seconds() / 3600.0)
    if age_hours <= 24.0:
        score += 10
    elif age_hours <= 72.0:
        score += 5

    certified = bool(item.trust_attestation)
    if criteria.prefer_certified and certified:
        score += 10
    return min(100, score), certified


def qualify_opportunities(
    items: Sequence[RawOpportunity],
    criteria: SearchCriteria,
    *,
    now: datetime | None = None,
) -> list[QualifiedOpportunity]:
    """Deduplicate, apply deterministic hard filters, score fit (0..100), and rank."""
    now_dt = now or datetime.now(UTC)
    seen_hashes: set[str] = set()
    qualified: list[QualifiedOpportunity] = []
    req_stack = {s.strip().lower() for s in criteria.stack}

    for item in items:
        c_hash = canonical_opportunity_hash(item.source_url, item.entity, item.published_at)
        if c_hash in seen_hashes:
            continue
        seen_hashes.add(c_hash)
        if not _matches_hard_filters(item, criteria, req_stack, now_dt):
            continue

        score, certified = _compute_fit_score(item, criteria, now_dt)
        qualified.append(
            QualifiedOpportunity(
                id=item.id,
                title=item.title,
                source_url=item.source_url,
                fit_score=score,
                matched_signals=list(item.signals),
                missing_criteria=[],
                freshness_at=item.published_at,
                certified=certified,
            )
        )

    qualified.sort(key=lambda q: (-q.fit_score, q.id))
    return qualified[: criteria.limit]
