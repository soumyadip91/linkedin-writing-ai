"""Object storage backends and the Voyage embedding adapter (no network: moto and httpx MockTransport)."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import httpx
import pytest

from app.ai import registry
from app.ai.providers.voyage_provider import VoyageProvider
from app.ai.types import AIConfigurationError, AIRateLimited, AIRequestRejected, AIUnavailable
from app.domain.storage import LocalStorage, StorageError, new_key


async def test_local_storage_round_trip_and_traversal_guard(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = new_key(uuid.uuid4(), "files")
    await storage.put(key, b"data", "text/plain")
    assert await storage.get(key) == b"data"
    await storage.delete(key)
    with pytest.raises(StorageError):
        await storage.get(key)
    for bad in ("../../etc/passwd", "/etc/passwd", "ws/../../outside"):
        with pytest.raises(StorageError):
            await storage.put(bad, b"x", "text/plain")


async def test_s3_storage_encrypts_and_presigns_attachment_downloads(monkeypatch: pytest.MonkeyPatch) -> None:
    moto = pytest.importorskip("moto")
    from app.core.config import get_settings
    from app.domain.storage import S3Storage

    s = get_settings()
    from pydantic import SecretStr

    for name, value in {
        "s3_bucket": "test-bucket",
        "s3_region": "us-east-1",
        "s3_access_key_id": "test",
        "s3_secret_access_key": SecretStr("test"),
    }.items():
        monkeypatch.setattr(s, name, value)
    with moto.mock_aws():
        import boto3

        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="test-bucket")
        storage = S3Storage()
        await storage.put("ws/1/files/abc", b"hello", "application/pdf")
        assert await storage.get("ws/1/files/abc") == b"hello"
        head = storage.client.head_object(Bucket="test-bucket", Key="ws/1/files/abc")
        assert head["ServerSideEncryption"] == "AES256"
        url = await storage.download_url("ws/1/files/abc", "Q3 report.pdf", "application/pdf")
        assert url is not None
        assert "response-content-disposition=attachment" in url
        assert "X-Amz-Expires=300" in url
        await storage.delete("ws/1/files/abc")
        with pytest.raises(StorageError):
            await storage.get("ws/1/files/abc")


def _voyage(handler) -> VoyageProvider:  # type: ignore[no-untyped-def]
    return VoyageProvider(
        "test-key", model_id="voyage-4", dimensions=4, rerank_model="rerank-3", transport=httpx.MockTransport(handler)
    )


async def test_voyage_embed_request_shape_and_batching() -> None:
    bodies: list[dict] = []  # type: ignore[type-arg]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        assert request.headers["authorization"] == "Bearer test-key"
        data = [{"index": i, "embedding": [float(i)] * 4} for i in reversed(range(len(body["input"])))]
        return httpx.Response(200, json={"data": data, "usage": {"total_tokens": 7}})

    provider = _voyage(handler)
    vectors = await provider.embed([f"t{i}" for i in range(130)], "document")
    assert len(vectors) == 130
    assert vectors[1] == [1.0] * 4  # results re-ordered by index
    assert [len(b["input"]) for b in bodies] == [128, 2]
    assert bodies[0]["model"] == "voyage-4"
    assert bodies[0]["input_type"] == "document"
    assert bodies[0]["output_dimension"] == 4
    assert provider.last_usage_tokens == 14


@pytest.mark.parametrize(
    ("status", "error"),
    [(429, AIRateLimited), (401, AIConfigurationError), (500, AIUnavailable), (400, AIRequestRejected)],
)
async def test_voyage_error_mapping(status: int, error: type[Exception]) -> None:
    provider = _voyage(lambda r: httpx.Response(status, json={"detail": "x"}))
    with pytest.raises(error):
        await provider.embed(["a"], "query")


async def test_voyage_rejects_wrong_dimensions() -> None:
    provider = _voyage(lambda r: httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 2.0]}]}))
    with pytest.raises(AIRequestRejected):
        await provider.embed(["a"], "query")


def test_embeddings_not_configured_without_key() -> None:
    registry.register_embedding_provider(None)
    assert registry.embeddings_configured() is False
    with pytest.raises(AIConfigurationError):
        registry.embedding_provider()
    assert registry.embeddings_configured() is False
