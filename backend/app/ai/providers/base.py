"""Capability interfaces. Vendor SDKs are imported only inside adapters in this package."""

from __future__ import annotations

from typing import Literal, Protocol

from app.ai.types import GenerationRequest, GenerationResult


class TextGenerationProvider(Protocol):
    name: str

    async def generate(self, request: GenerationRequest) -> GenerationResult: ...


class EmbeddingProvider(Protocol):
    name: str
    model_id: str
    dimensions: int

    last_usage_tokens: int

    async def embed(self, texts: list[str], input_type: Literal["document", "query"]) -> list[list[float]]: ...

    async def rerank(self, query: str, documents: list[str], top_k: int) -> list[tuple[int, float]]: ...


class SearchProvider(Protocol):
    name: str

    async def search(self, query: str, max_results: int) -> list[dict[str, str]]: ...
