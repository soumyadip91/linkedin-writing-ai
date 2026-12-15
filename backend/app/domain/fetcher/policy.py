"""URL and network policy for outbound fetches (SSRF defence). See docs/SECURITY.md §5.4."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.core.config import get_settings

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


class FetchBlocked(Exception):
    """The URL or one of its resolved addresses is not allowed. Never retried."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


TRACKING_PARAMS = re.compile(r"^(utm_[a-z]+|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|igshid|_hs[a-z]+|ref_src)$", re.I)
_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
_EXTRA_BLOCKED = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),  # carrier-grade NAT
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("198.18.0.0/15"),  # benchmarking
)


@dataclass(frozen=True)
class ParsedUrl:
    scheme: str
    host: str  # lowercase, IDNA-encoded, no brackets
    port: int
    path_and_query: str
    url: str  # canonical form of the URL that will be requested


def is_public_ip(ip: IPAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None and not is_public_ip(ip.sixtofour):
            return False
        if ip.teredo is not None:
            return False
        if any(ip in net for net in _NAT64):
            return False
    if any(ip in net for net in _EXTRA_BLOCKED if net.version == ip.version):
        return False
    return bool(ip.is_global) and not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified
    )


def parse_url(raw: str) -> ParsedUrl:
    """Syntactic checks done before any network activity."""
    s = get_settings()
    raw = raw.strip()
    if len(raw) > 2048 or any(ord(c) < 0x21 for c in raw):
        raise FetchBlocked("invalid_url", "This address is not a valid web URL.")
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise FetchBlocked("invalid_url", "This address is not a valid web URL.") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise FetchBlocked("scheme_not_allowed", "Only http and https addresses can be imported.")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise FetchBlocked("credentials_in_url", "Addresses containing a user name or password are not allowed.")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise FetchBlocked("invalid_url", "This address has no host name.")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise FetchBlocked("invalid_url", "This host name is not valid.") from exc
    port = port or (443 if scheme == "https" else 80)
    if port not in s.fetch_allowed_ports:
        raise FetchBlocked("port_not_allowed", "Only standard web ports can be used.")
    literal = _ip_literal(host)
    if literal is not None and not is_public_ip(literal):
        raise FetchBlocked("ssrf_blocked", "This address points to a private or reserved network.")
    if literal is None and (host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".home.arpa"))):
        raise FetchBlocked("ssrf_blocked", "This address points to a private or reserved network.")
    path = parts.path or "/"
    query = f"?{parts.query}" if parts.query else ""
    netloc_host = f"[{host}]" if ":" in host else host
    default_port = (scheme == "https" and port == 443) or (scheme == "http" and port == 80)
    netloc = netloc_host if default_port else f"{netloc_host}:{port}"
    return ParsedUrl(scheme, host, port, path + query, urlunsplit((scheme, netloc, path, parts.query, "")))


def _ip_literal(host: str) -> IPAddress | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    # Legacy numeric forms browsers and libc accept: 2130706433, 0x7f000001, 0177.0.0.1, 127.1
    if re.fullmatch(r"(0x[0-9a-f]+|\d+)(\.(0x[0-9a-f]+|\d+)){0,3}", host):
        try:
            import socket

            return ipaddress.ip_address(socket.inet_ntoa(socket.inet_aton(host)))
        except OSError:
            raise FetchBlocked("invalid_url", "This address is not valid.") from None
    return None


def normalize_url(raw: str) -> str:
    """Canonical URL for duplicate detection: lowercase host, no fragment, no tracking params, sorted query."""
    parsed = parse_url(raw)
    parts = urlsplit(parsed.url)
    query = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not TRACKING_PARAMS.match(k))
    path = parts.path if parts.path != "/" else ""
    return urlunsplit((parts.scheme, parts.netloc, path, urlencode(query), ""))
