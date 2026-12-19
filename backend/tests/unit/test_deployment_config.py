"""Deployment-facing configuration: rate-limit keys behind proxies (TRUSTED_PROXY_HOPS) and provider URLs."""

from __future__ import annotations

import pytest
from starlette.requests import Request

from app.core import rate_limit
from app.core.config import get_settings


def request(peer: str, forwarded: str | None = None) -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded is not None else []
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers, "client": (peer, 1234)})


@pytest.fixture
def hops(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    def set_hops(n: int) -> None:
        monkeypatch.setattr(get_settings(), "trusted_proxy_hops", n)

    return set_hops


def test_without_trusted_proxies_the_header_is_ignored(hops) -> None:  # type: ignore[no-untyped-def]
    hops(0)
    assert rate_limit.client_ip(request("10.0.0.5", "203.0.113.9")) == "10.0.0.5"


def test_client_is_counted_from_the_right(hops) -> None:  # type: ignore[no-untyped-def]
    hops(2)  # platform edge, then the web app's /api proxy
    assert rate_limit.client_ip(request("10.0.0.5", "203.0.113.9, 10.0.0.2")) == "203.0.113.9"


def test_a_forged_left_entry_does_not_choose_the_bucket(hops) -> None:  # type: ignore[no-untyped-def]
    hops(2)
    forged = "1.2.3.4, 5.6.7.8, 203.0.113.9, 10.0.0.2"
    assert rate_limit.client_ip(request("10.0.0.5", forged)) == "203.0.113.9"


def test_short_chain_and_garbage(hops) -> None:  # type: ignore[no-untyped-def]
    hops(3)
    assert rate_limit.client_ip(request("10.0.0.5", "203.0.113.9, 10.0.0.2")) == "203.0.113.9"
    assert rate_limit.client_ip(request("10.0.0.5", "not-an-ip, 10.0.0.2, 10.0.0.3")) == "10.0.0.5"
    assert rate_limit.client_ip(request("10.0.0.5")) == "10.0.0.5"
    hops(1)
    assert rate_limit.client_ip(request("10.0.0.5", "2001:db8::1")) == "2001:db8::1"


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("postgres://u:p@db:5432/app", "postgresql+asyncpg://u:p@db:5432/app"),
        ("postgresql://u:p@db/app", "postgresql+asyncpg://u:p@db/app"),
        ("postgresql+asyncpg://u:p@db/app", "postgresql+asyncpg://u:p@db/app"),
    ],
)
def test_provider_database_urls_use_asyncpg(given: str, expected: str) -> None:
    from app.core.config import Settings

    assert Settings(database_url=given).database_url == expected
