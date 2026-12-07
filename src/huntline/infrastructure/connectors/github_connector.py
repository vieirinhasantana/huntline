"""GitHub public repository issues connector for Huntline OSS discovery."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from huntline.domain.entities import OpportunityDomain, RawOpportunity
from huntline.domain.url_policy import validate_http_url

logger = logging.getLogger(__name__)


def _parse_iso_dt(raw: Any) -> datetime:
    if isinstance(raw, str) and raw:
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


class GitHubIssuesConnector:
    """Fetches open GitHub issues/bounties from public repos as normalized opportunities."""

    def __init__(
        self,
        *,
        source_id: str,
        repos: Sequence[str],
        token: str | None = None,
        labels: Sequence[str] = (),
        domain: OpportunityDomain = OpportunityDomain.CUSTOM,
        region: str | None = None,
        language: str | None = None,
        per_repo_limit: int = 30,
        api_base_url: str = "https://api.github.com",
        transport: httpx.AsyncBaseTransport | None = None,
        max_concurrency: int = 4,
        fail_fast: bool = False,
    ) -> None:
        self.source_id = source_id
        self.source_type = "github"
        self.repos = [r.strip().strip("/") for r in repos if r.strip()]
        self._token = token
        self._labels = [lbl.strip() for lbl in labels if lbl.strip()]
        self.domain = domain
        self.region = region
        self.language = language
        self._per_repo_limit = max(1, min(100, per_repo_limit))
        self._api_base = api_base_url.rstrip("/")
        self._transport = transport
        self._max_concurrency = max(1, max_concurrency)
        self._fail_fast = fail_fast

    def _issue_to_opportunity(self, repo: str, issue: dict[str, Any]) -> RawOpportunity | None:
        if "pull_request" in issue:
            return None
        title = str(issue.get("title") or "").strip()
        html_url = str(issue.get("html_url") or "").strip()
        if not title or not html_url:
            return None
        raw_labels = issue.get("labels") or []
        label_names = [
            str(lbl["name"]).strip()
            for lbl in raw_labels
            if isinstance(lbl, dict) and lbl.get("name")
        ]
        return RawOpportunity(
            source_id=self.source_id,
            domain=self.domain,
            title=title,
            entity=repo,
            source_url=html_url,
            region=self.region,
            language=self.language,
            stack=label_names,
            signals=label_names or ["github_issue"],
            published_at=_parse_iso_dt(issue.get("created_at")),
            raw_payload=issue,
        )

    async def _fetch_repo(self, client: httpx.AsyncClient, repo: str) -> list[RawOpportunity]:
        url = f"{self._api_base}/repos/{repo}/issues"
        validate_http_url(url)
        params: dict[str, str | int] = {"state": "open", "per_page": self._per_repo_limit}
        if self._labels:
            params["labels"] = ",".join(self._labels)
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, list):
            return []
        items: list[RawOpportunity] = []
        for entry in payload:
            if isinstance(entry, dict):
                opp = self._issue_to_opportunity(repo, entry)
                if opp is not None:
                    items.append(opp)
        return items

    async def fetch(self) -> list[RawOpportunity]:
        """Fetch open issues concurrently across all configured repositories."""
        if not self.repos:
            return []
        headers = {"Accept": "application/vnd.github+json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        sem = asyncio.Semaphore(self._max_concurrency)

        async with httpx.AsyncClient(
            transport=self._transport, headers=headers, timeout=10.0
        ) as client:

            async def _safe_fetch(repo: str) -> list[RawOpportunity]:
                try:
                    async with sem:
                        return await self._fetch_repo(client, repo)
                except (httpx.HTTPError, ValueError) as exc:
                    if self._fail_fast:
                        raise
                    logger.warning("Failed fetching GitHub repo %s: %s", repo, exc)
                    return []

            batches = await asyncio.gather(*(_safe_fetch(repo) for repo in self.repos))

        return [item for batch in batches for item in batch]
