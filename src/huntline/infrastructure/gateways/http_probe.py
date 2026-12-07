"""HTTP target reachability probe adapter with loop-scoped pooled AsyncClient."""

from __future__ import annotations

import asyncio
from types import TracebackType

import httpx

from huntline.domain.ports import ProbeOutcome


class HttpxTargetProbe:
    """Async HTTP probe verifying target URL status codes using pooled connections."""

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._client_loop: asyncio.AbstractEventLoop | None = None

    @property
    def allow_private_hosts(self) -> bool:
        return self._transport is not None

    async def __aenter__(self) -> HttpxTargetProbe:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    def _get_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if (
            self._client is None
            or self._client.is_closed
            or self._client_loop is not loop
        ):
            self._client = httpx.AsyncClient(
                transport=self._transport, timeout=5.0, follow_redirects=True
            )
            self._client_loop = loop
        return self._client

    async def aclose(self) -> None:
        """Close the internally managed AsyncClient if open."""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None
        self._client_loop = None

    async def probe(self, url: str) -> ProbeOutcome:
        try:
            client = self._get_client()
            resp = await client.get(url)
            reachable = resp.is_success
            reason = "OK" if reachable else f"Target returned HTTP {resp.status_code}"
            return ProbeOutcome(
                reachable=reachable,
                status_code=resp.status_code,
                reason=reason,
            )
        except httpx.HTTPError as exc:
            return ProbeOutcome(
                reachable=False,
                status_code=None,
                reason=f"HTTP verification error: {exc}",
            )
