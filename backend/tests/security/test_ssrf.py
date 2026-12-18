"""SSRF attack suite for URL imports (docs/SECURITY.md §5.4).

The policy is tested directly. The fetch client is tested with an injected resolver (to simulate DNS answers,
including rebinding to private addresses) and an httpx MockTransport (no real network).
"""

from __future__ import annotations

import gzip
import ipaddress
from collections.abc import Callable

import httpx
import pytest

from app.domain.fetcher.client import FetchError, SafeFetcher
from app.domain.fetcher.policy import FetchBlocked, IPAddress, is_public_ip, normalize_url, parse_url

PUBLIC = ipaddress.ip_address("93.184.215.14")

# ------------------------------------------------------------------------------------------------- policy


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://127.1/",
        "http://2130706433/",  # decimal 127.0.0.1
        "http://0x7f000001/",  # hex
        "http://0177.0.0.1/",  # octal
        "http://0/",
        "http://10.0.0.5/",
        "http://172.16.3.4/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",  # cloud metadata
        "http://100.64.0.1/",  # carrier-grade NAT
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",  # IPv4-mapped IPv6
        "http://[::ffff:a9fe:a9fe]/",  # mapped metadata address
        "http://[fd00::1]/",  # unique local
        "http://[fe80::1]/",  # link local
        "http://[64:ff9b::a00:1]/",  # NAT64 of 10.0.0.1
        "http://[2002:7f00:1::]/",  # 6to4 of 127.0.0.1
        "http://localhost/",
        "http://LOCALHOST./",
        "http://printer.local/",
        "http://db.internal/",
        "http://api.localhost/",
        "http://224.0.0.1/",
        "http://255.255.255.255/",
    ],
)
def test_private_and_reserved_destinations_are_blocked(url: str) -> None:
    with pytest.raises(FetchBlocked) as info:
        parse_url(url)
    assert info.value.code in {"ssrf_blocked", "invalid_url"}


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("file:///etc/passwd", "scheme_not_allowed"),
        ("gopher://example.com/", "scheme_not_allowed"),
        ("ftp://example.com/file", "scheme_not_allowed"),
        ("javascript:alert(1)", "scheme_not_allowed"),
        ("https://user:pass@example.com/", "credentials_in_url"),
        ("https://example.com@evil.com/", "credentials_in_url"),
        ("http://example.com:22/", "port_not_allowed"),
        ("http://example.com:6379/", "port_not_allowed"),
        ("https://exa mple.com/", "invalid_url"),
        ("https://example.com/\r\nHost: evil", "invalid_url"),
        ("https://" + "a" * 3000 + ".com/", "invalid_url"),
        ("https:///nohost", "invalid_url"),
        ("http://example.com:99999/", "invalid_url"),
    ],
)
def test_malformed_and_disallowed_urls_are_rejected(url: str, code: str) -> None:
    with pytest.raises(FetchBlocked) as info:
        parse_url(url)
    assert info.value.code == code


def test_public_urls_are_accepted_and_canonicalised() -> None:
    parsed = parse_url("HTTPS://Example.COM/Path?q=1#frag")
    assert parsed.host == "example.com"
    assert parsed.port == 443
    assert parsed.url == "https://example.com/Path?q=1"
    assert parse_url("https://bücher.example/").host == "xn--bcher-kva.example"


def test_normalize_url_removes_tracking_and_orders_query() -> None:
    a = normalize_url("https://Example.com/post/?utm_source=x&b=2&a=1&fbclid=abc#top")
    b = normalize_url("https://example.com/post/?a=1&b=2")
    assert a == b == "https://example.com/post/?a=1&b=2"


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("8.8.8.8", True),
        ("2606:4700:4700::1111", True),
        ("10.1.2.3", False),
        ("::ffff:10.0.0.1", False),
        ("2001::1", False),  # Teredo
        ("198.18.0.1", False),
        ("192.0.0.8", False),
    ],
)
def test_is_public_ip(address: str, public: bool) -> None:
    assert is_public_ip(ipaddress.ip_address(address)) is public


# ------------------------------------------------------------------------------------------------- client

Handler = Callable[[httpx.Request], httpx.Response]


def resolver_for(table: dict[str, list[str]]) -> Callable[[str, int], object]:
    async def resolve(host: str, port: int) -> list[IPAddress]:
        if host not in table:
            raise FetchError("dns_failed", "not found")
        return [ipaddress.ip_address(a) for a in table[host]]

    return resolve


def fetcher(handler: Handler, dns: dict[str, list[str]] | None = None) -> tuple[SafeFetcher, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return handler(request)

    table = dns or {"example.com": [str(PUBLIC)], "cdn.example.net": ["93.184.215.15"]}
    return SafeFetcher(resolver=resolver_for(table), transport=httpx.MockTransport(wrapped)), seen  # type: ignore[arg-type]


HTML = (
    b"<html><head><title>T</title></head><body><article>" + b"<p>Readable text.</p>" * 20 + b"</article></body></html>"
)


async def test_fetch_pins_the_validated_ip_and_keeps_host_and_sni() -> None:
    f, seen = fetcher(lambda r: httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=HTML))
    result = await f.fetch("https://example.com/article")
    assert result.kind == "html"
    assert result.charset == "utf-8"
    assert result.robots_allowed is True
    page = seen[-1]
    assert page.url.host == str(PUBLIC)  # connected to the validated address, not re-resolved
    assert page.headers["host"] == "example.com"
    assert page.extensions["sni_hostname"] == "example.com"


async def test_dns_answer_with_any_private_address_is_blocked() -> None:
    f, seen = fetcher(lambda r: httpx.Response(200), dns={"example.com": [str(PUBLIC), "10.0.0.7"]})
    with pytest.raises(FetchBlocked):
        await f.fetch("https://example.com/")
    assert seen == []


async def test_dns_rebinding_to_metadata_is_blocked() -> None:
    f, seen = fetcher(lambda r: httpx.Response(200), dns={"rebind.example": ["169.254.169.254"]})
    with pytest.raises(FetchBlocked):
        await f.fetch("http://rebind.example/latest/meta-data/")
    assert seen == []


async def test_redirect_to_private_address_is_blocked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://127.0.0.1:80/admin"})

    f, seen = fetcher(handler)
    with pytest.raises(FetchBlocked):
        await f.fetch("https://example.com/go")
    assert all(r.url.host != "127.0.0.1" for r in seen)


async def test_redirect_to_internal_hostname_is_blocked() -> None:
    f, _ = fetcher(lambda r: httpx.Response(301, headers={"location": "http://metadata.internal/"}))
    with pytest.raises(FetchBlocked):
        await f.fetch("https://example.com/go")


async def test_redirect_to_disallowed_scheme_is_blocked() -> None:
    f, _ = fetcher(lambda r: httpx.Response(302, headers={"location": "file:///etc/passwd"}))
    with pytest.raises(FetchBlocked) as info:
        await f.fetch("https://example.com/go")
    assert info.value.code == "scheme_not_allowed"


async def test_public_redirects_are_followed_and_revalidated() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["host"] == "example.com":
            return httpx.Response(301, headers={"location": "https://cdn.example.net/final"})
        return httpx.Response(200, headers={"content-type": "text/html"}, content=HTML)

    f, seen = fetcher(handler)
    result = await f.fetch("https://example.com/start")
    assert result.final_url == "https://cdn.example.net/final"
    assert seen[-1].url.host == "93.184.215.15"


async def test_redirect_loops_stop() -> None:
    f, _ = fetcher(lambda r: httpx.Response(302, headers={"location": "/again"}))
    with pytest.raises(FetchError) as info:
        await f.fetch("https://example.com/loop")
    assert info.value.code == "too_many_redirects"


async def test_oversized_body_is_cut_off_by_declared_length() -> None:
    f, _ = fetcher(
        lambda r: httpx.Response(200, headers={"content-type": "text/html", "content-length": str(50 * 1024 * 1024)})
    )
    with pytest.raises(FetchError) as info:
        await f.fetch("https://example.com/huge")
    assert info.value.code == "too_large"


async def test_compressed_bomb_is_cut_off_after_decoding(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "fetch_max_bytes", 1024 * 1024)
    bomb = gzip.compress(b"a" * (5 * 1024 * 1024))
    f, _ = fetcher(
        lambda r: httpx.Response(200, headers={"content-type": "text/plain", "content-encoding": "gzip"}, content=bomb)
    )
    with pytest.raises(FetchError) as info:
        await f.fetch("https://example.com/bomb.txt")
    assert info.value.code == "too_large"


@pytest.mark.parametrize("content_type", ["application/octet-stream", "image/png", "application/x-msdownload", ""])
async def test_disallowed_content_types_are_rejected(content_type: str) -> None:
    f, _ = fetcher(lambda r: httpx.Response(200, headers={"content-type": content_type}, content=b"data"))
    with pytest.raises(FetchError) as info:
        await f.fetch("https://example.com/file")
    assert info.value.code == "unsupported_content_type"


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (401, "paywalled_or_login", False),
        (402, "paywalled_or_login", False),
        (403, "paywalled_or_login", False),
        (404, "not_found", False),
        (429, "site_unavailable", True),
        (503, "site_unavailable", True),
        (418, "http_error", False),
    ],
)
async def test_http_status_mapping(status: int, code: str, retryable: bool) -> None:
    f, _ = fetcher(lambda r: httpx.Response(status, headers={"content-type": "text/html"}, content=b"x"))
    with pytest.raises(FetchError) as info:
        await f.fetch("https://example.com/page")
    assert (info.value.code, info.value.retryable) == (code, retryable)


async def test_robots_disallow_is_respected() -> None:
    def transport(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, content=b"User-agent: *\nDisallow: /private\n")
        return httpx.Response(200, headers={"content-type": "text/html"}, content=HTML)

    f = SafeFetcher(resolver=resolver_for({"example.com": [str(PUBLIC)]}), transport=httpx.MockTransport(transport))  # type: ignore[arg-type]
    with pytest.raises(FetchError) as info:
        await f.fetch("https://example.com/private/report")
    assert info.value.code == "robots_disallowed"
    assert (await f.fetch("https://example.com/public")).robots_allowed is True


async def test_robots_server_error_means_try_later() -> None:
    def transport(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(500)
        return httpx.Response(200, headers={"content-type": "text/html"}, content=HTML)

    f = SafeFetcher(resolver=resolver_for({"example.com": [str(PUBLIC)]}), transport=httpx.MockTransport(transport))  # type: ignore[arg-type]
    with pytest.raises(FetchError) as info:
        await f.fetch("https://example.com/page")
    assert (info.value.code, info.value.retryable) == ("robots_unavailable", True)


async def test_connection_errors_are_retryable() -> None:
    def transport(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    f = SafeFetcher(resolver=resolver_for({"example.com": [str(PUBLIC)]}), transport=httpx.MockTransport(transport))  # type: ignore[arg-type]
    with pytest.raises(FetchError) as info:
        await f.fetch("https://example.com/page")
    assert info.value.retryable


async def test_environment_proxies_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://10.0.0.1:3128")
    f, seen = fetcher(lambda r: httpx.Response(200, headers={"content-type": "text/plain"}, content=b"plain text body"))
    await f.fetch("https://example.com/notes.txt")
    assert seen[-1].url.host == str(PUBLIC)
