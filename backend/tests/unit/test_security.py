"""Unit tests for password hashing, token helpers, JWTs and password policy."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt

from app.core.config import get_settings
from app.core.security import (
    constant_time_equals,
    create_access_token,
    decode_access_token,
    hash_password,
    hash_token,
    new_opaque_token,
    password_problems,
    verify_password,
)


def test_password_hash_roundtrip_and_salting() -> None:
    first = hash_password("a-long-enough-passphrase")
    second = hash_password("a-long-enough-passphrase")
    assert first.startswith("$argon2id$")
    assert first != second  # unique salt per hash
    assert verify_password(first, "a-long-enough-passphrase")
    assert not verify_password(first, "a-long-enough-passphrasE")


def test_verify_password_rejects_garbage_hash() -> None:
    assert verify_password("not-a-hash", "whatever") is False


def test_opaque_tokens_are_unique_and_hashed() -> None:
    tokens = {new_opaque_token() for _ in range(200)}
    assert len(tokens) == 200
    token = next(iter(tokens))
    assert len(token) >= 40
    digest = hash_token(token)
    assert isinstance(digest, bytes) and len(digest) == 32
    assert hash_token(token) == digest
    assert constant_time_equals(token, token)
    assert not constant_time_equals(token, token + "x")


def test_access_token_roundtrip() -> None:
    user_id, workspace_id, session_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    token, expires_at = create_access_token(
        user_id=user_id, workspace_id=workspace_id, session_id=session_id, roles=["user"]
    )
    assert expires_at > datetime.now(UTC)
    claims = decode_access_token(token)
    assert claims is not None
    assert (claims.user_id, claims.workspace_id, claims.session_id) == (user_id, workspace_id, session_id)
    assert list(claims.roles) == ["user"]


def test_access_token_rejects_tampering_expiry_and_wrong_type() -> None:
    s = get_settings()
    token, _ = create_access_token(user_id=uuid.uuid4(), workspace_id=uuid.uuid4(), session_id=uuid.uuid4(), roles=[])
    assert decode_access_token(token[:-2] + ("AA" if token[-2:] != "AA" else "BB")) is None
    assert decode_access_token("not.a.jwt") is None

    now = datetime.now(UTC)
    base = {
        "sub": str(uuid.uuid4()),
        "ws": str(uuid.uuid4()),
        "sid": str(uuid.uuid4()),
        "roles": [],
        "iat": now,
    }
    secret = s.jwt_secret.get_secret_value()
    expired = jwt.encode({**base, "typ": "access", "exp": now - timedelta(seconds=5)}, secret, algorithm="HS256")
    assert decode_access_token(expired) is None
    wrong_type = jwt.encode({**base, "typ": "refresh", "exp": now + timedelta(minutes=5)}, secret, algorithm="HS256")
    assert decode_access_token(wrong_type) is None
    wrong_key = jwt.encode(
        {**base, "typ": "access", "exp": now + timedelta(minutes=5)},
        "another-secret-of-sufficient-length-123",
        algorithm="HS256",
    )
    assert decode_access_token(wrong_key) is None
    none_alg = jwt.encode({**base, "typ": "access", "exp": now + timedelta(minutes=5)}, None, algorithm="none")
    assert decode_access_token(none_alg) is None


def test_password_policy() -> None:
    assert password_problems("short", "a@example.com")
    assert password_problems("password1234", "a@example.com")  # common
    assert password_problems("aaaaaaaaaaaaaaaa", "a@example.com")  # too few distinct characters
    assert password_problems("jane.doe-secret-words", "jane.doe@example.com")  # contains email local part
    assert password_problems("correct-horse-battery-staple-42", "jane@example.com") == []
