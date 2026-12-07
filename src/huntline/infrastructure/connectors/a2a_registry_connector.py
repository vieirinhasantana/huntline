"""Public A2A Agent Card registry connector with concurrent HTTP fetching."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

import httpx
from core_auth import AuthVerificationError, PublicKeyInput, verify_attestation

from huntline.domain.entities import OpportunityDomain, RawOpportunity
from huntline.domain.url_policy import validate_http_url

logger = logging.getLogger(__name__)


def _verify_card_attestation(
    token: str | None, trusted_keys: tuple[PublicKeyInput, ...]
) -> str | None:
    if not token:
        return None
    if not trusted_keys:
        return token
    for key in trusted_keys:
        try:
            verify_attestation(token, key)
            return token
        except AuthVerificationError:
            continue
    return None


class A2ARegistryConnector:
    """Fetches public /.well-known/agent-card.json endpoints concurrently as opportunities."""

    def __init__(
        self,
        *,
        source_id: str,
        card_urls: list[str],
        region: str | None = None,
        language: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        max_concurrency: int = 8,
        fail_fast: bool = False,
        trust_public_keys: Sequence[PublicKeyInput] = (),
    ) -> None:
        self.source_id = source_id
        self.source_type = "a2a_registry"
        self.card_urls = list(card_urls)
        self.region = region
        self.language = language
        self._transport = transport
        self._max_concurrency = max(1, max_concurrency)
        self._fail_fast = fail_fast
        self._trust_public_keys = tuple(trust_public_keys)

    def _card_to_opportunity(self, url: str, card: dict[str, object]) -> RawOpportunity:
        name = str(card.get("name", "Unnamed Agent"))
        raw_skills = card.get("skills")
        skills = raw_skills if isinstance(raw_skills, list) else []
        skill_ids = [str(s.get("id", "")) for s in skills if isinstance(s, dict)]
        raw_auth = card.get("authentication")
        raw_schemes = raw_auth.get("schemes") if isinstance(raw_auth, dict) else []
        auth_schemes = [str(s) for s in raw_schemes] if isinstance(raw_schemes, list) else []
        signals = [*auth_schemes, *skill_ids]
        raw_trust = card.get("trust_attestation") or card.get("trustAttestation")
        verified_trust = _verify_card_attestation(
            str(raw_trust) if isinstance(raw_trust, str) else None,
            self._trust_public_keys,
        )
        return RawOpportunity(
            source_id=self.source_id,
            domain=OpportunityDomain.A2A_AGENTS,
            title=name,
            entity=name,
            source_url=str(card.get("url") or url),
            region=self.region,
            language=self.language,
            stack=[s for s in skill_ids if s],
            signals=[s for s in signals if s],
            trust_attestation=verified_trust,
            raw_payload=card,
        )

    async def fetch(self) -> list[RawOpportunity]:
        """Fetch all configured Agent Card URLs concurrently with optional fault isolation."""
        if not self.card_urls:
            return []
        for url in self.card_urls:
            validate_http_url(url)

        sem = asyncio.Semaphore(self._max_concurrency)
        async with httpx.AsyncClient(transport=self._transport, timeout=10.0) as client:

            async def _fetch_one(url: str) -> RawOpportunity | None:
                try:
                    async with sem:
                        resp = await client.get(url)
                    resp.raise_for_status()
                    return self._card_to_opportunity(url, resp.json())
                except (httpx.HTTPError, ValueError) as exc:
                    if self._fail_fast:
                        raise
                    logger.warning("Failed fetching Agent Card %s: %s", url, exc)
                    return None

            raw_items = await asyncio.gather(*(_fetch_one(u) for u in self.card_urls))
        return [item for item in raw_items if item is not None]
