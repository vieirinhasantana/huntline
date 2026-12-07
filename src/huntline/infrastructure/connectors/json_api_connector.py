"""Generic public JSON API feed connector for Huntline OSS discovery."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from huntline.domain.entities import OpportunityDomain, RawOpportunity
from huntline.domain.url_policy import validate_http_url

logger = logging.getLogger(__name__)


def _coerce_str_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(v).strip() for v in raw if v is not None and str(v).strip()]
    if isinstance(raw, str) and raw.strip():
        return [s.strip() for s in raw.split(",") if s.strip()]
    return []


class JSONAPIConnector:
    """Fetches public JSON lists/endpoints with SSRF guard into RawOpportunity items."""

    def __init__(
        self,
        *,
        source_id: str,
        feed_url: str,
        domain: OpportunityDomain = OpportunityDomain.B2B_LEADS,
        items_key: str | None = "items",
        title_field: str = "title",
        url_field: str = "url",
        entity_field: str = "entity",
        region_field: str = "region",
        language_field: str = "language",
        stack_field: str = "stack",
        signals_field: str = "signals",
        value_field: str = "value",
        region: str | None = None,
        language: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.source_id = source_id
        self.source_type = "json_api"
        self.feed_url = feed_url
        self.domain = domain
        self._items_key = items_key
        self._title_field = title_field
        self._url_field = url_field
        self._entity_field = entity_field
        self._region_field = region_field
        self._language_field = language_field
        self._stack_field = stack_field
        self._signals_field = signals_field
        self._value_field = value_field
        self.region = region
        self.language = language
        self._transport = transport

    def _extract_rows(self, payload: Any) -> list[dict[str, Any]]:
        if isinstance(payload, list):
            return [r for r in payload if isinstance(r, dict)]
        if isinstance(payload, dict) and self._items_key:
            nested = payload.get(self._items_key)
            if isinstance(nested, list):
                return [r for r in nested if isinstance(r, dict)]
        return []

    def _row_to_opportunity(self, row: dict[str, Any]) -> RawOpportunity | None:
        title = str(row.get(self._title_field) or "").strip()
        url = str(row.get(self._url_field) or "").strip()
        if not title or not url:
            return None
        raw_val = row.get(self._value_field)
        value: float | None = None
        if isinstance(raw_val, int | float):
            value = float(raw_val)
        stack = _coerce_str_list(row.get(self._stack_field))
        signals = _coerce_str_list(row.get(self._signals_field)) or stack or ["json_item"]
        return RawOpportunity(
            source_id=self.source_id,
            domain=self.domain,
            title=title,
            entity=str(row.get(self._entity_field) or title),
            source_url=url,
            region=str(row.get(self._region_field)) if row.get(self._region_field) else self.region,
            language=(
                str(row.get(self._language_field))
                if row.get(self._language_field)
                else self.language
            ),
            stack=stack,
            signals=signals,
            value=value,
            raw_payload=row,
        )

    async def fetch(self) -> list[RawOpportunity]:
        """Fetch and normalize JSON opportunities from the configured feed URL."""
        validate_http_url(self.feed_url)
        async with httpx.AsyncClient(transport=self._transport, timeout=10.0) as client:
            resp = await client.get(self.feed_url)
            resp.raise_for_status()
            payload = resp.json()

        items: list[RawOpportunity] = []
        for row in self._extract_rows(payload):
            opp = self._row_to_opportunity(row)
            if opp is not None:
                items.append(opp)
        return items
