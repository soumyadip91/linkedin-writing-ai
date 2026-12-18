"""Web search behind a provider interface (D-07: Tavily first).

The provider returns candidate URLs and snippets only. Snippets are never used as evidence: every source is
fetched through the SSRF-safe fetcher and claims are verified against the fetched text.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Protocol

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class SearchHit:
    url: str
    title: str | None
    snippet: str | None
    published_at: date | None
    rank: int
    score: float | None = None


class SearchError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class SearchProvider(Protocol):
    name: str

    async def search(self, query: str, *, max_results: int, recency_days: int | None) -> list[SearchHit]: ...


def _time_range(recency_days: int | None) -> str | None:
    if recency_days is None:
        return None
    if recency_days <= 1:
        return "day"
    if recency_days <= 7:
        return "week"
    if recency_days <= 31:
        return "month"
    if recency_days <= 366:
        return "year"
    return None


def _parse_date(value: object) -> date | None:
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


class TavilyProvider:
    """Tavily Search API: POST {base}/search with a bearer key. Basic depth costs one credit per call."""

    name = "tavily"

    def __init__(self, api_key: str, base_url: str, timeout: float, transport: httpx.AsyncBaseTransport | None = None):
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._transport = transport

    async def search(self, query: str, *, max_results: int, recency_days: int | None) -> list[SearchHit]:
        body: dict[str, object] = {
            "query": query[:400],
            "search_depth": "basic",
            "max_results": max(1, min(20, max_results)),
            "include_answer": False,
            "include_raw_content": False,
            "include_images": False,
            "include_published_date": True,
        }
        if time_range := _time_range(recency_days):
            body["time_range"] = time_range
        try:
            async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
                response = await client.post(
                    f"{self._base_url}/search",
                    json=body,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                )
        except httpx.TimeoutException as exc:
            raise SearchError("search_timeout", "The search provider did not respond in time.", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise SearchError(
                "search_unreachable", "The search provider could not be reached.", retryable=True
            ) from exc
        if response.status_code in (401, 403):
            raise SearchError("search_auth", "The search provider rejected the configured API key.")
        if response.status_code == 429:
            raise SearchError("search_rate_limited", "The search provider is rate limiting requests.", retryable=True)
        if response.status_code >= 500:
            raise SearchError("search_unavailable", "The search provider is unavailable.", retryable=True)
        if response.status_code != 200:
            raise SearchError("search_failed", f"The search provider returned HTTP {response.status_code}.")
        try:
            data = response.json()
        except ValueError as exc:
            raise SearchError("search_bad_response", "The search provider returned an unreadable response.") from exc
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            raise SearchError("search_bad_response", "The search provider returned an unexpected response.")
        hits: list[SearchHit] = []
        for position, item in enumerate(results, start=1):
            if not isinstance(item, dict) or not isinstance(item.get("url"), str):
                continue
            score = item.get("score")
            hits.append(
                SearchHit(
                    url=item["url"],
                    title=item["title"][:500] if isinstance(item.get("title"), str) else None,
                    snippet=item["content"][:1000] if isinstance(item.get("content"), str) else None,
                    published_at=_parse_date(item.get("published_date")),
                    rank=position,
                    score=float(score) if isinstance(score, int | float) else None,
                )
            )
        return hits


_provider: SearchProvider | None = None


def register_search_provider(provider: SearchProvider | None) -> None:
    """Install a test double. Refused in staging and production."""
    global _provider
    if get_settings().is_production_like:
        raise RuntimeError("Registering custom search providers is not allowed in staging or production.")
    _provider = provider


def search_provider() -> SearchProvider | None:
    if _provider is not None:
        return _provider
    settings = get_settings()
    if settings.tavily_api_key is None or not settings.tavily_api_key.get_secret_value():
        return None
    return TavilyProvider(
        settings.tavily_api_key.get_secret_value(), settings.tavily_base_url, settings.tavily_timeout_seconds
    )


def search_configured() -> bool:
    return search_provider() is not None
