"""SSRF-safe HTTP fetcher for URL imports. See docs/SECURITY.md §5.4.

Every hop (the first request, each redirect and robots.txt) goes through the same steps:

1. `parse_url` — scheme, credentials, port and IP-literal checks, before any network activity.
2. Resolve DNS here, and refuse if **any** resolved address is not public.
3. Connect to the validated IP itself (pinning), sending the original Host header and TLS SNI, and
   verifying the certificate against the original host name. A DNS answer that changes between the check
   and the connection (DNS rebinding) cannot redirect the request to a private address.
4. Redirects are followed manually, at most `fetch_max_redirects`, and every hop is re-validated.

Responses are streamed with a byte cap (applied after content decoding, so compressed bombs are caught),
a connect timeout and an overall deadline, and only HTML, PDF, plain text and Markdown are accepted.
The environment's proxy settings are ignored on purpose (`trust_env=False`): pinning must not be undone by
a proxy resolving the name again. In production, egress additionally goes through a proxy with the same
denylist (defence in depth, configured at the network layer).
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.core.config import get_settings
from app.domain.fetcher.policy import FetchBlocked, IPAddress, ParsedUrl, is_public_ip, parse_url

Resolver = Callable[[str, int], Awaitable[list[IPAddress]]]

ALLOWED_CONTENT_TYPES = {
    "text/html": "html",
    "application/xhtml+xml": "html",
    "application/pdf": "pdf",
    "text/plain": "text",
    "text/markdown": "markdown",
    "text/x-markdown": "markdown",
}
REDIRECT_STATUSES = {301, 302, 303, 307, 308}
ROBOTS_MAX_BYTES = 512 * 1024


class FetchError(Exception):
    """A fetch that did not produce a usable document. `retryable` marks transient failures."""

    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass(frozen=True)
class FetchResult:
    requested_url: str
    final_url: str
    status: int
    content_type: str  # bare media type, lowercase
    kind: str  # html | pdf | text | markdown
    charset: str | None
    body: bytes
    robots_allowed: bool | None  # None when robots.txt was not consulted


async def system_resolver(host: str, port: int) -> list[IPAddress]:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FetchError("dns_failed", "This web address could not be found.", retryable=False) from exc
    addresses: list[IPAddress] = []
    for _family, _type, _proto, _canon, sockaddr in infos:
        ip = ipaddress.ip_address(str(sockaddr[0]).split("%", 1)[0])
        if ip not in addresses:
            addresses.append(ip)
    return addresses


class SafeFetcher:
    def __init__(self, *, resolver: Resolver | None = None, transport: httpx.AsyncBaseTransport | None = None):
        self.resolver = resolver or system_resolver
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        s = get_settings()
        timeout = httpx.Timeout(s.fetch_total_timeout_seconds, connect=s.fetch_connect_timeout_seconds)
        return httpx.AsyncClient(
            transport=self.transport,
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            headers={
                "User-Agent": s.fetch_user_agent,
                "Accept": ", ".join(ALLOWED_CONTENT_TYPES) + ";q=0.9, */*;q=0.1",
            },
        )

    async def _pin(self, target: ParsedUrl) -> tuple[str, str]:
        """Resolve and validate; return the IP-based URL to request and the Host header value."""
        try:
            literal = ipaddress.ip_address(target.host)
        except ValueError:
            literal = None
        addresses = [literal] if literal is not None else await self.resolver(target.host, target.port)
        if not addresses:
            raise FetchError("dns_failed", "This web address could not be found.")
        if not all(is_public_ip(ip) for ip in addresses):
            raise FetchBlocked("ssrf_blocked", "This address points to a private or reserved network.")
        ip = addresses[0]
        ip_host = f"[{ip}]" if ip.version == 6 else str(ip)
        default_port = (target.scheme == "https" and target.port == 443) or (
            target.scheme == "http" and target.port == 80
        )
        authority = target.host if default_port else f"{target.host}:{target.port}"
        if ":" in target.host:  # IPv6 literal host
            authority = f"[{target.host}]" if default_port else f"[{target.host}]:{target.port}"
        return f"{target.scheme}://{ip_host}:{target.port}{target.path_and_query}", authority

    async def _get(self, client: httpx.AsyncClient, target: ParsedUrl, max_bytes: int) -> tuple[httpx.Response, bytes]:
        pinned_url, host_header = await self._pin(target)
        request = client.build_request(
            "GET", pinned_url, headers={"Host": host_header}, extensions={"sni_hostname": target.host}
        )
        try:
            response = await client.send(request, stream=True)
        except httpx.TimeoutException as exc:
            raise FetchError("fetch_timeout", "The website took too long to respond.", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise FetchError("fetch_failed", "The website could not be reached.", retryable=True) from exc
        try:
            if response.status_code in REDIRECT_STATUSES:
                return response, b""
            declared = response.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise FetchError("too_large", "The page is larger than the import limit.")
            chunks: list[bytes] = []
            total = 0
            try:
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise FetchError("too_large", "The page is larger than the import limit.")
                    chunks.append(chunk)
            except httpx.TimeoutException as exc:
                raise FetchError("fetch_timeout", "The website took too long to respond.", retryable=True) from exc
            except httpx.DecodingError as exc:
                raise FetchError("fetch_failed", "The website sent a response that could not be decoded.") from exc
            except httpx.HTTPError as exc:
                raise FetchError(
                    "fetch_failed", "The connection to the website was interrupted.", retryable=True
                ) from exc
            return response, b"".join(chunks)
        finally:
            await response.aclose()

    async def _follow(self, client: httpx.AsyncClient, url: str, max_bytes: int) -> tuple[str, httpx.Response, bytes]:
        s = get_settings()
        current = url
        for _hop in range(s.fetch_max_redirects + 1):
            target = parse_url(current)
            response, body = await self._get(client, target, max_bytes)
            if response.status_code not in REDIRECT_STATUSES:
                return target.url, response, body
            location = response.headers.get("location")
            if not location:
                raise FetchError("fetch_failed", "The website sent a redirect without a destination.")
            current = urljoin(target.url, location)
        raise FetchError("too_many_redirects", "The address redirects too many times.")

    async def _robots_allowed(self, client: httpx.AsyncClient, url: str) -> bool:
        """RFC 9309: 4xx means no restrictions; 5xx or an unreachable robots.txt means do not fetch for now."""
        parts = urlsplit(url)
        robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
        try:
            _final, response, body = await self._follow(client, robots_url, ROBOTS_MAX_BYTES)
        except FetchBlocked:
            raise
        except FetchError as exc:
            if exc.code == "too_large":
                return True
            raise FetchError(
                "robots_unavailable", "The website's robots.txt could not be read; try again later.", retryable=True
            ) from exc
        if 400 <= response.status_code < 500:
            return True
        if response.status_code >= 500:
            raise FetchError(
                "robots_unavailable", "The website's robots.txt could not be read; try again later.", retryable=True
            )
        parser = RobotFileParser()
        parser.parse(body.decode("utf-8", errors="replace").splitlines())
        agent = get_settings().fetch_user_agent.split("/", 1)[0]
        return parser.can_fetch(agent, url)

    async def fetch(self, raw_url: str) -> FetchResult:
        s = get_settings()
        start = parse_url(raw_url)
        try:
            async with asyncio.timeout(s.fetch_total_timeout_seconds * 2), self._client() as client:
                robots_allowed: bool | None = None
                if s.fetch_respect_robots:
                    robots_allowed = await self._robots_allowed(client, start.url)
                    if not robots_allowed:
                        raise FetchError(
                            "robots_disallowed", "This website does not allow automated access to this page."
                        )
                final_url, response, body = await self._follow(client, start.url, s.fetch_max_bytes)
        except TimeoutError as exc:
            raise FetchError("fetch_timeout", "The website took too long to respond.", retryable=True) from exc

        status = response.status_code
        if status in (401, 402, 403):
            raise FetchError("paywalled_or_login", "This page needs a login or subscription, so it cannot be imported.")
        if status in (404, 410):
            raise FetchError("not_found", "The page was not found.")
        if status == 429 or status >= 500:
            raise FetchError("site_unavailable", "The website is not available right now.", retryable=True)
        if status != 200:
            raise FetchError("http_error", f"The website answered with status {status}.")

        media_type, _, params = response.headers.get("content-type", "").partition(";")
        media_type = media_type.strip().lower()
        kind = ALLOWED_CONTENT_TYPES.get(media_type)
        if kind is None:
            raise FetchError("unsupported_content_type", "This address does not point to a web page, PDF or text file.")
        charset = None
        for param in params.split(";"):
            key, _, value = param.strip().partition("=")
            if key.lower() == "charset" and value:
                charset = value.strip("\"' ").lower()
        if not body.strip():
            raise FetchError("empty_response", "The page is empty.")
        return FetchResult(
            requested_url=start.url,
            final_url=final_url,
            status=status,
            content_type=media_type,
            kind=kind,
            charset=charset,
            body=body,
            robots_allowed=robots_allowed,
        )
