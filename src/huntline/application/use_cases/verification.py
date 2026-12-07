"""Real-time opportunity / Agent Card liveness and deadline verification use case."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from huntline.domain.entities import RawOpportunity, VerificationResult
from huntline.domain.ports import HuntlineRepository, TargetProbe
from huntline.domain.url_policy import check_target_url_safety


def _is_within_deadline(opp: RawOpportunity | None, now_dt: datetime) -> bool:
    if opp is None:
        return True
    if opp.expires_at is not None and opp.expires_at <= now_dt:
        return False
    return not (opp.deadline_at is not None and opp.deadline_at <= now_dt)


class TargetVerificationUseCase:
    """Validates target URL safety, opportunity deadline, and live HTTP status."""

    def __init__(
        self,
        *,
        store: HuntlineRepository,
        target_probe: TargetProbe | None = None,
    ) -> None:
        self._store = store
        self._probe = target_probe

    async def verify_target(
        self, target: str, *, now: datetime | None = None
    ) -> VerificationResult:
        """Revalidate in real time if an opportunity or Agent Card URL is active & in-deadline."""
        if self._probe is None:
            raise RuntimeError("TargetProbe is not configured")

        now_dt = now or datetime.now(UTC)
        opp = await asyncio.to_thread(self._store.get_opportunity_by_id_or_url, target)
        url = opp.source_url if opp is not None else target
        within_deadline = _is_within_deadline(opp, now_dt)

        status_code: int | None = None
        reachable = False
        reason = "OK"
        block_reason = check_target_url_safety(
            url, allow_private_hosts=self._probe.allow_private_hosts
        )
        if block_reason is not None:
            reason = block_reason
        else:
            outcome = await self._probe.probe(url)
            status_code = outcome.status_code
            reachable = outcome.reachable
            reason = outcome.reason

        if not within_deadline:
            reason = "Opportunity expired or past deadline"

        active = reachable and within_deadline
        if opp is not None and active:
            await asyncio.to_thread(self._store.mark_verified, opp.id, now_dt)

        return VerificationResult(
            target=url,
            active=active,
            status_code=status_code,
            within_deadline=within_deadline,
            verified_at=now_dt,
            reason=reason,
        )
