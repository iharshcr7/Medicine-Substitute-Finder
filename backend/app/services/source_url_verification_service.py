"""Safe technical checking of source URLs (never a licensing decision).

Blocks SSRF targets (localhost, private, link-local, reserved and multicast
addresses), validates every redirect hop, applies timeouts and a response-size
limit, and never executes downloaded content.

A successful HTTP response proves only accessibility. It is never proof of
authenticity or licensing, and it never changes a document's review status.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

import httpx

USER_AGENT = "MedicineFinderSourceVerifier/1.0"
DEFAULT_TIMEOUT_SECONDS = 8.0
DEFAULT_MAX_BYTES = 1024 * 1024
MAX_REDIRECTS = 5
REDIRECT_STATUSES = {301, 302, 303, 307, 308}

OUTCOME_ACCESSIBLE = "accessible"
OUTCOME_INACCESSIBLE = "inaccessible"
OUTCOME_FAILED = "verification_failed"
OUTCOME_BLOCKED = "blocked"


class SourceUrlError(ValueError):
    """Invalid or unsafe source URL."""


@dataclass(frozen=True)
class SourceCheckResult:
    requested_url: str
    final_url: str | None
    hostname: str | None
    http_status: int | None
    accessible: bool
    outcome: str
    error: str | None
    checked_at: str
    redirect_count: int = 0

    def as_dict(self) -> dict:
        return {
            "requested_url": self.requested_url,
            "final_url": self.final_url,
            "hostname": self.hostname,
            "http_status": self.http_status,
            "accessible": self.accessible,
            "outcome": self.outcome,
            "error": self.error,
            "checked_at": self.checked_at,
            "redirect_count": self.redirect_count,
        }


def _internal_hosts() -> set[str]:
    return {
        host.strip().lower()
        for host in os.getenv("RAG_INTERNAL_SOURCE_HOSTS", "").split(",")
        if host.strip()
    }


def validate_source_url(url: str) -> object:
    """Validate syntax and scheme; raises SourceUrlError when unsafe."""
    parsed = urlsplit(str(url or "").strip())
    if parsed.scheme not in ("http", "https"):
        raise SourceUrlError("Source URL must be an absolute http(s) URL")
    if not parsed.hostname:
        raise SourceUrlError("Source URL must include a hostname")
    if parsed.username or parsed.password:
        raise SourceUrlError("Source URL must not contain credentials")
    internal = parsed.hostname.lower() in _internal_hosts()
    if parsed.scheme != "https" and not internal:
        raise SourceUrlError("External source URLs must use https")
    if parsed.port is not None and parsed.port not in (80, 443) and not internal:
        raise SourceUrlError("Source URL uses a non-standard port")
    return parsed


def _is_blocked_ip(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return True
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return not address.is_global


def _resolve_host_ips(hostname: str) -> set[str]:
    """Resolve a hostname to every address it may connect to (patchable)."""
    infos = socket.getaddrinfo(hostname, None)
    return {info[4][0] for info in infos}


def _http_fetch(url: str, *, address: str, timeout_seconds: float,
                max_bytes: int) -> tuple[int, dict, int]:
    """Stream a GET pinned to one validated IP.

    The TCP connection goes to `address` (an IP literal, so no second DNS
    lookup), while the Host header and TLS SNI/certificate verification keep
    the original hostname.
    """
    parsed = urlsplit(url)
    hostname = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    host_header = hostname if parsed.port is None else f"{hostname}:{port}"
    netloc = f"[{address}]" if ":" in address else address
    if parsed.port is not None:
        netloc = f"{netloc}:{parsed.port}"
    pinned_url = urlunsplit((
        parsed.scheme, netloc, parsed.path or "/", parsed.query, "",
    ))
    headers = {"Host": host_header, "User-Agent": USER_AGENT, "Accept": "*/*"}
    extensions = {"sni_hostname": hostname} if parsed.scheme == "https" else {}

    read = 0
    with httpx.Client(
        follow_redirects=False,
        timeout=httpx.Timeout(timeout_seconds),
        headers=headers,
    ) as client:
        with client.stream("GET", pinned_url, extensions=extensions) as response:
            status = response.status_code
            response_headers = {
                key.lower(): value for key, value in response.headers.items()
            }
            for chunk in response.iter_bytes():
                read += len(chunk)
                if read > max_bytes:
                    break
    return status, response_headers, read


class SourceUrlVerifier:
    def __init__(self, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
                 max_bytes: int = DEFAULT_MAX_BYTES):
        self.timeout_seconds = timeout_seconds
        self.max_bytes = max_bytes

    def check(self, url: str) -> SourceCheckResult:
        requested = str(url or "").strip()
        checked_at = datetime.now(timezone.utc).isoformat()
        current = requested
        last_host = None
        for redirect in range(MAX_REDIRECTS + 1):
            try:
                parsed = validate_source_url(current)
            except SourceUrlError as exc:
                return SourceCheckResult(
                    requested, current, last_host, None, False, OUTCOME_FAILED,
                    str(exc), checked_at, redirect,
                )
            last_host = parsed.hostname
            try:
                addresses = _resolve_host_ips(parsed.hostname)
            except OSError as exc:
                return SourceCheckResult(
                    requested, current, last_host, None, False, OUTCOME_FAILED,
                    f"Hostname could not be resolved ({type(exc).__name__})",
                    checked_at, redirect,
                )
            if not addresses:
                return SourceCheckResult(
                    requested, current, last_host, None, False, OUTCOME_FAILED,
                    "Hostname resolved to no addresses", checked_at, redirect,
                )
            blocked = sorted(address for address in addresses if _is_blocked_ip(address))
            if blocked:
                return SourceCheckResult(
                    requested, current, last_host, None, False, OUTCOME_BLOCKED,
                    f"Host resolves to blocked non-public address(es): {', '.join(blocked)}",
                    checked_at, redirect,
                )
            # Pin the connection to one validated address; the hostname is
            # kept only for Host/SNI/certificate verification.
            ordered = sorted(addresses)
            address = next(
                (value for value in ordered if ":" not in value), ordered[0]
            )

            try:
                status, headers, size = _http_fetch(
                    current, address=address,
                    timeout_seconds=self.timeout_seconds, max_bytes=self.max_bytes,
                )
            except httpx.TimeoutException:
                return SourceCheckResult(
                    requested, current, last_host, None, False, OUTCOME_FAILED,
                    "Request timed out", checked_at, redirect,
                )
            except Exception as exc:
                return SourceCheckResult(
                    requested, current, last_host, None, False, OUTCOME_FAILED,
                    f"Request failed ({type(exc).__name__})", checked_at, redirect,
                )

            if size > self.max_bytes:
                return SourceCheckResult(
                    requested, current, last_host, status, False, OUTCOME_FAILED,
                    "Response exceeded the size limit", checked_at, redirect,
                )
            if status in REDIRECT_STATUSES:
                location = headers.get("location")
                if not location:
                    return SourceCheckResult(
                        requested, current, last_host, status, False,
                        OUTCOME_INACCESSIBLE, "Redirect without Location header",
                        checked_at, redirect,
                    )
                current = urljoin(current, location)
                continue
            accessible = 200 <= status < 400
            return SourceCheckResult(
                requested, current, last_host, status, accessible,
                OUTCOME_ACCESSIBLE if accessible else OUTCOME_INACCESSIBLE,
                None if accessible else f"HTTP status {status}", checked_at, redirect,
            )
        return SourceCheckResult(
            requested, current, last_host, None, False, OUTCOME_FAILED,
            f"More than {MAX_REDIRECTS} redirects", checked_at, MAX_REDIRECTS,
        )
