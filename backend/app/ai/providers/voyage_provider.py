"""Voyage AI embeddings and rerank (HTTP API, https://docs.voyageai.com/reference/embeddings-api)."""

from __future__ import annotations

import time
from typing import Any, Literal

import httpx

from app.ai.types import AIConfigurationError, AIRateLimited, AIRequestRejected, AIUnavailable

MAX_BATCH = 128  # API allows 1,000 inputs and 320K tokens per request; smaller batches keep retries cheap


class VoyageProvider:
    name = "voyage"

    def __init__(
        self,
        api_key: str | None,
        *,
        model_id: str,
        dimensions: int,
        rerank_model: str,
        base_url: str = "https://api.voyageai.com/v1",
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not api_key:
            raise AIConfigurationError("VOYAGE_API_KEY is not configured.")
        self.model_id = model_id
        self.dimensions = dimensions
        self.rerank_model = rerank_model
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(60.0, connect=10.0),
            transport=transport,
        )
        self.last_usage_tokens = 0

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self._client.post(path, json=body)
        except httpx.TimeoutException as exc:
            raise AIUnavailable("The embedding provider timed out.") from exc
        except httpx.HTTPError as exc:
            raise AIUnavailable("Could not reach the embedding provider.") from exc
        if response.status_code == 429:
            raise AIRateLimited("The embedding provider is rate limiting requests.")
        if response.status_code in (401, 403):
            raise AIConfigurationError("The embedding provider rejected the configured credentials.")
        if response.status_code >= 500:
            raise AIUnavailable("The embedding provider is temporarily unavailable.")
        if response.status_code >= 400:
            raise AIRequestRejected("The embedding provider rejected the request.")
        data: dict[str, Any] = response.json()
        return data

    async def embed(self, texts: list[str], input_type: Literal["document", "query"]) -> list[list[float]]:
        vectors: list[list[float]] = []
        self.last_usage_tokens = 0
        for start in range(0, len(texts), MAX_BATCH):
            batch = texts[start : start + MAX_BATCH]
            data = await self._post(
                "/embeddings",
                {
                    "input": batch,
                    "model": self.model_id,
                    "input_type": input_type,
                    "output_dimension": self.dimensions,
                    "truncation": True,
                },
            )
            items = sorted(data["data"], key=lambda item: item["index"])
            if len(items) != len(batch) or any(len(i["embedding"]) != self.dimensions for i in items):
                raise AIRequestRejected("The embedding provider returned an unexpected response.")
            vectors.extend(i["embedding"] for i in items)
            self.last_usage_tokens += int(data.get("usage", {}).get("total_tokens", 0))
        return vectors

    async def rerank(self, query: str, documents: list[str], top_k: int) -> list[tuple[int, float]]:
        started = time.perf_counter()
        data = await self._post(
            "/rerank", {"query": query, "documents": documents, "model": self.rerank_model, "top_k": top_k}
        )
        self.last_latency_ms = int((time.perf_counter() - started) * 1000)
        self.last_usage_tokens = int(data.get("usage", {}).get("total_tokens", 0))
        return [(int(item["index"]), float(item["relevance_score"])) for item in data["data"]]
