"""Pure HTTP/HTTPS and SSRF safety URL validation rules."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse


def validate_http_url(url: str) -> None:
    """Validate that url uses http/https and includes a hostname."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Unsupported URL scheme or host: {url!r}")


def check_target_url_safety(url: str, *, allow_private_hosts: bool = False) -> str | None:
    """Return a block reason if url violates scheme or SSRF rules, else None."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme not in ("http", "https") or not host:
        return f"Unsupported target URL: {url!r}"
    if allow_private_hosts:
        return None
    if host == "localhost" or host.endswith(".localhost"):
        return f"Private target host is not allowed: {host!r}"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return f"Private/reserved target IP is not allowed: {host!r}"
    return None
