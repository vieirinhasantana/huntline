"""RSS 2.0 XML feed connector with XXE/DTD protection."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

from huntline.domain.entities import OpportunityDomain, RawOpportunity
from huntline.domain.url_policy import validate_http_url


def _parse_pub_date(pub_raw: str) -> datetime:
    if not pub_raw:
        return datetime.now(UTC)
    try:
        parsed = parsedate_to_datetime(pub_raw)
        return parsed.astimezone(UTC) if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return datetime.now(UTC)


class RSSFeedConnector:
    """Fetches and parses RSS 2.0 XML feeds into normalized RawOpportunity records."""

    def __init__(
        self,
        *,
        source_id: str,
        feed_url: str,
        domain: OpportunityDomain = OpportunityDomain.B2B_LEADS,
        region: str | None = None,
        language: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.source_id = source_id
        self.source_type = "rss"
        self.feed_url = feed_url
        self.domain = domain
        self.region = region
        self.language = language
        self._transport = transport

    def _parse_item(self, elem: ET.Element) -> RawOpportunity | None:
        title = (elem.findtext("title") or "").strip()
        link = (elem.findtext("link") or "").strip()
        if not title or not link:
            return None
        published_at = _parse_pub_date((elem.findtext("pubDate") or "").strip())
        categories = [
            c.text.strip() for c in elem.findall("category") if c.text and c.text.strip()
        ]
        return RawOpportunity(
            source_id=self.source_id,
            domain=self.domain,
            title=title,
            entity=title,
            source_url=link,
            region=self.region,
            language=self.language,
            stack=categories,
            signals=categories or ["rss_item"],
            published_at=published_at,
        )

    async def fetch(self) -> list[RawOpportunity]:
        validate_http_url(self.feed_url)
        async with httpx.AsyncClient(transport=self._transport, timeout=10.0) as client:
            resp = await client.get(self.feed_url)
            resp.raise_for_status()

        upper_xml = resp.text.upper()
        if "<!DOCTYPE" in upper_xml or "<!ENTITY" in upper_xml:
            raise ValueError("XML DTD/ENTITY declarations are forbidden")

        root = ET.fromstring(resp.text)
        items: list[RawOpportunity] = []
        for elem in root.findall(".//item"):
            parsed = self._parse_item(elem)
            if parsed is not None:
                items.append(parsed)
        return items
