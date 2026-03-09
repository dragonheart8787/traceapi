"""SSRF protection — block requests to private/internal IPs with redirect re-checking."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

BLOCKED_NETWORKS = [
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
]

BLOCKED_HOSTNAMES = {
    "localhost",
    "metadata.google.internal",
    "metadata.internal",
    "instance-data",
    "metadata",
}

ALLOWED_SCHEMES = {"http", "https"}

# Configurable domain lists (set via config)
_domain_allowlist: set[str] | None = None
_domain_denylist: set[str] = set()


class SSRFError(Exception):
    pass


def configure_domain_policy(
    allowlist: set[str] | None = None,
    denylist: set[str] | None = None,
) -> None:
    """Configure domain allowlist/denylist. If allowlist is set, ONLY those domains are permitted."""
    global _domain_allowlist, _domain_denylist
    _domain_allowlist = allowlist
    if denylist:
        _domain_denylist = denylist


def _is_private_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    for net in BLOCKED_NETWORKS:
        if addr in net:
            return True
    return False


def _check_hostname(hostname: str) -> None:
    """Check hostname against blocked list and domain policy."""
    hostname_lower = hostname.lower()

    if hostname_lower in BLOCKED_HOSTNAMES:
        raise SSRFError(f"Blocked hostname: {hostname}")

    if _domain_denylist and hostname_lower in _domain_denylist:
        raise SSRFError(f"Hostname in denylist: {hostname}")

    if _domain_allowlist is not None:
        if hostname_lower not in _domain_allowlist:
            # Check parent domains
            parts = hostname_lower.split(".")
            allowed = False
            for i in range(len(parts)):
                parent = ".".join(parts[i:])
                if parent in _domain_allowlist:
                    allowed = True
                    break
            if not allowed:
                raise SSRFError(f"Hostname not in allowlist: {hostname}")


def _resolve_and_check(hostname: str, port: int | None) -> list[str]:
    """Resolve DNS and verify all IPs are safe. Returns resolved IPs."""
    try:
        results = socket.getaddrinfo(hostname, port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise SSRFError(f"DNS resolution failed for {hostname}: {exc}") from exc

    ips = []
    for family, _type, _proto, _canonname, sockaddr in results:
        ip_str = sockaddr[0]
        if _is_private_ip(ip_str):
            raise SSRFError(f"Blocked private IP {ip_str} resolved from {hostname}")
        ips.append(ip_str)

    if not ips:
        raise SSRFError(f"No valid IPs resolved for {hostname}")
    return ips


def validate_url(url: str) -> str:
    """Validate a URL is safe to fetch. Returns the validated URL.

    Raises SSRFError if the URL targets a private/internal address.
    """
    parsed = urlparse(url)

    if parsed.scheme not in ALLOWED_SCHEMES:
        raise SSRFError(f"Blocked scheme: {parsed.scheme}")

    hostname = parsed.hostname
    if not hostname:
        raise SSRFError("No hostname in URL")

    _check_hostname(hostname)
    _resolve_and_check(hostname, parsed.port)

    return url


def validate_redirect(original_url: str, redirect_url: str, hop: int, max_hops: int = 5) -> str:
    """Validate a redirect target — re-checks DNS and IP for each hop.

    Raises SSRFError if the redirect is unsafe or exceeds max hops.
    """
    if hop >= max_hops:
        raise SSRFError(f"Too many redirects ({hop}/{max_hops})")

    parsed = urlparse(redirect_url)

    if parsed.scheme not in ALLOWED_SCHEMES:
        raise SSRFError(f"Redirect to blocked scheme: {parsed.scheme}")

    hostname = parsed.hostname
    if not hostname:
        raise SSRFError("Redirect to URL with no hostname")

    _check_hostname(hostname)
    _resolve_and_check(hostname, parsed.port)

    return redirect_url
