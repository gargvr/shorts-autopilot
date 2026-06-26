"""
net_guard — minimal SSRF guard for user-supplied source URLs.

Only used by the `upload` source flavour in fetch.py (a directly-supplied video
URL). The default YouTube path never calls it. It blocks the obvious foot-guns:
non-HTTP(S) schemes, localhost, and private / loopback / link-local / cloud
metadata IP ranges, so a stray `file://` or `http://169.254.169.254/...` can't
make the downloader fetch something local.

Stdlib-only. Best-effort, not a substitute for network egress policy.
"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


class UnsafeURLError(ValueError):
    """Raised when a URL resolves to a non-public / disallowed address."""


def _is_public_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def assert_public_url(url: str) -> None:
    """Raise UnsafeURLError unless `url` is http(s) and resolves to a public IP."""
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https"):
        raise UnsafeURLError(f"Only http(s) URLs are allowed, got {parsed.scheme!r}.")
    host = parsed.hostname
    if not host:
        raise UnsafeURLError("URL has no host.")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"Could not resolve host {host!r}: {exc}") from exc
    for info in infos:
        ip = info[4][0]
        if not _is_public_ip(ip):
            raise UnsafeURLError(f"Host {host!r} resolves to non-public address {ip}.")
