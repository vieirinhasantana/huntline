"""HTTP target reachability probe adapter implementing TargetProbe."""

from __future__ import annotations

import httpx

from huntline.domain.ports import ProbeOutcome


class HttpxTargetProbe:
    """Async HTTP probe verifying target URL status codes."""

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    @property
    def allow_private_hosts(self) -> bool:
        return self._transport is not None

    async def probe(self, url: str) -> ProbeOutcome:
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=5.0, follow_redirects=True
            ) as client:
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
