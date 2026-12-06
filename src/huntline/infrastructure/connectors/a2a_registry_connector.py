"""Public A2A Agent Card registry connector."""

from __future__ import annotations

import httpx

from huntline.domain.entities import OpportunityDomain, RawOpportunity
from huntline.domain.url_policy import validate_http_url


class A2ARegistryConnector:
    """Fetches public /.well-known/agent-card.json endpoints as A2A agent opportunities."""

    def __init__(
        self,
        *,
        source_id: str,
        card_urls: list[str],
        region: str | None = None,
        language: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.source_id = source_id
        self.source_type = "a2a_registry"
        self.card_urls = list(card_urls)
        self.region = region
        self.language = language
        self._transport = transport

    async def fetch(self) -> list[RawOpportunity]:
        results: list[RawOpportunity] = []
        async with httpx.AsyncClient(transport=self._transport, timeout=10.0) as client:
            for url in self.card_urls:
                validate_http_url(url)
                resp = await client.get(url)
                resp.raise_for_status()
                card = resp.json()
                name = str(card.get("name", "Unnamed Agent"))
                skills = card.get("skills") or []
                skill_ids = [str(s.get("id", "")) for s in skills if isinstance(s, dict)]
                auth_schemes = (card.get("authentication") or {}).get("schemes") or []
                signals = [*auth_schemes, *skill_ids]
                results.append(
                    RawOpportunity(
                        source_id=self.source_id,
                        domain=OpportunityDomain.A2A_AGENTS,
                        title=name,
                        entity=name,
                        source_url=str(card.get("url") or url),
                        region=self.region,
                        language=self.language,
                        stack=[s for s in skill_ids if s],
                        signals=[s for s in signals if s],
                        trust_attestation=card.get("trust_attestation"),
                        raw_payload=card,
                    )
                )
        return results
