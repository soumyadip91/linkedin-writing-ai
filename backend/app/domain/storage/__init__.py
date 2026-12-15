"""Private object storage for uploaded files, fetched snapshots and extracted text.

Keys are random and namespaced by workspace (`ws/{workspace_id}/...`). Objects are never served from our
domain: downloads go through short-lived presigned URLs with `Content-Disposition: attachment`.
"""

from __future__ import annotations

import asyncio
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from app.core.config import StorageBackend, get_settings


class StorageError(Exception):
    pass


class ObjectStorage(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> None: ...
    async def get(self, key: str) -> bytes: ...
    async def delete(self, key: str) -> None: ...
    async def download_url(self, key: str, filename: str, content_type: str) -> str | None: ...


def new_key(workspace_id: uuid.UUID, kind: str) -> str:
    return f"ws/{workspace_id}/{kind}/{uuid.uuid4().hex}"


class LocalStorage:
    """Filesystem storage for development and tests. Has no download URLs (the API streams instead)."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise StorageError("Invalid storage key")
        return path

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        await asyncio.to_thread(write)

    async def get(self, key: str) -> bytes:
        try:
            return await asyncio.to_thread(self._path(key).read_bytes)
        except FileNotFoundError as exc:
            raise StorageError("Object not found") from exc

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, True)

    async def download_url(self, key: str, filename: str, content_type: str) -> str | None:
        return None


class S3Storage:
    """S3-compatible storage (AWS S3, Cloudflare R2, MinIO) via boto3 in worker threads."""

    def __init__(self) -> None:
        import boto3
        from botocore.config import Config

        s = get_settings()
        if not s.s3_bucket:
            raise StorageError("S3_BUCKET is not configured")
        self.bucket = s.s3_bucket
        self.ttl = s.download_url_ttl_seconds
        self.client = boto3.client(
            "s3",
            endpoint_url=s.s3_endpoint_url,
            region_name=s.s3_region,
            aws_access_key_id=s.s3_access_key_id,
            aws_secret_access_key=s.s3_secret_access_key.get_secret_value() if s.s3_secret_access_key else None,
            # Signature V4 for every request and presigned URL (V2 is deprecated and rejected by many providers).
            config=Config(signature_version="s3v4", retries={"mode": "standard", "max_attempts": 3}),
        )

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(
            self.client.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            ServerSideEncryption="AES256",
        )

    async def get(self, key: str) -> bytes:
        try:
            response = await asyncio.to_thread(self.client.get_object, Bucket=self.bucket, Key=key)
        except self.client.exceptions.NoSuchKey as exc:
            raise StorageError("Object not found") from exc
        return await asyncio.to_thread(response["Body"].read)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self.client.delete_object, Bucket=self.bucket, Key=key)

    async def download_url(self, key: str, filename: str, content_type: str) -> str | None:
        disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
        url: str = await asyncio.to_thread(
            self.client.generate_presigned_url,
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "ResponseContentDisposition": disposition,
                "ResponseContentType": content_type,
            },
            ExpiresIn=self.ttl,
        )
        return url


@lru_cache
def get_storage() -> ObjectStorage:
    s = get_settings()
    if s.storage_backend is StorageBackend.S3:
        return S3Storage()
    return LocalStorage(s.storage_local_dir)
