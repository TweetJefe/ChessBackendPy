import asyncio
import hashlib
import threading
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest

from cg_backend.auth.credentials.passwords import PasswordService
from cg_backend.auth.domain import (
    AuthIdentity,
    InvalidInput,
    InvalidToken,
    TokenPair,
    normalize_username,
    validate_password,
)
from cg_backend.auth.sessions.tokens import (
    AccessTokens,
    random_refresh_token,
    refresh_digest,
)

SECRET = "unit-test-only-secret-" * 4


@pytest.mark.parametrize("username", ["Alice", "ABC_123", "u" * 32])
def test_username_normalization(username):
    assert normalize_username(username) == username.lower()


@pytest.mark.parametrize(
    "username", ["ab", "a" * 33, " alice", "alice ", "álîce", "Ａlice", "a\nb", "abc\n", None, 123]
)
def test_username_rejects_noncanonical_input(username):
    with pytest.raises(InvalidInput):
        normalize_username(username)


def test_password_validation_preserves_unicode_and_whitespace():
    validate_password(" " * 12)
    validate_password("🔑" * 128)
    validate_password("  forêt секрет  ")


@pytest.mark.parametrize("password", ["x" * 11, "x" * 129, None, b"abcdefghijkl"])
def test_password_rejects_bad_type_or_length(password):
    with pytest.raises(InvalidInput):
        validate_password(password)


async def test_argon2_password_verification_missing_user_and_wrong_password():
    service = PasswordService()
    password = "  forêt secret  "
    hashed = await service.hash(password)
    assert hashed.startswith("$argon2id$")
    assert password not in hashed
    assert await service.verify(password, hashed) == (True, None)
    assert await service.verify(password.strip(), hashed) == (False, None)
    assert await service.verify("different-password", hashed) == (False, None)
    assert await service.verify(password, None) == (False, None)


async def test_hash_cancellation_keeps_worker_capacity_until_thread_finishes():
    first_started = threading.Event()
    second_started = threading.Event()
    release_first = threading.Event()

    class BlockingHasher:
        @staticmethod
        def hash(password):
            if password == "first-password":
                first_started.set()
                assert release_first.wait(5), "Hash worker was never released"
            else:
                second_started.set()
            return "hashed"

    service = PasswordService(max_concurrency=1)
    service._passwords = BlockingHasher()
    first = asyncio.create_task(service.hash("first-password"))
    assert await asyncio.to_thread(first_started.wait, 2)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    second = asyncio.create_task(service.hash("second-password"))
    try:
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not second_started.is_set()
        assert not second.done()
    finally:
        release_first.set()
    assert await asyncio.wait_for(second, 2) == "hashed"


def test_access_token_roundtrip_and_unique_token_id():
    tokens = AccessTokens(SECRET)
    player, session = uuid4(), uuid4()
    now = datetime.now(UTC).replace(microsecond=0)
    token = tokens.issue(player, session, now)
    claims = tokens.decode(token)
    assert claims.player_id == player
    assert claims.session_id == session
    assert claims.issued_at == now
    assert claims.expires_at == now + timedelta(seconds=900)
    assert tokens.issue(player, session, now) != token
    assert SECRET not in repr(tokens)


def payload():
    issued = int((datetime.now(UTC) - timedelta(seconds=120)).timestamp())
    return {
        "sub": str(uuid4()),
        "sid": str(uuid4()),
        "jti": str(uuid4()),
        "iss": "cg-backend",
        "aud": "cg-api",
        "token_use": "access",
        "iat": issued,
        "nbf": issued,
        "exp": issued + 900,
    }


def test_access_token_rejects_tampered_signature_wrong_key_and_refresh_token():
    tokens = AccessTokens(SECRET)
    token = jwt.encode(payload(), SECRET, algorithm="HS256")
    prefix, signature = token.rsplit(".", 1)
    changed = ("A" if signature[0] != "A" else "B") + signature[1:]
    for bad in (f"{prefix}.{changed}", random_refresh_token(), "x" * 8193, "", None):
        with pytest.raises(InvalidToken):
            tokens.decode(bad)
    with pytest.raises(InvalidToken):
        AccessTokens("another-strong-secret" * 4).decode(token)


@pytest.mark.parametrize(
    "claim", ["sub", "sid", "jti", "iss", "aud", "iat", "nbf", "exp", "token_use"]
)
def test_access_token_requires_every_scoping_claim(claim):
    data = payload()
    del data[claim]
    with pytest.raises(InvalidToken):
        AccessTokens(SECRET).decode(jwt.encode(data, SECRET, algorithm="HS256"))


@pytest.mark.parametrize(
    ("claim", "value"),
    [
        ("aud", "some-other-api"),
        ("aud", ["cg-api"]),
        ("iss", "other-service"),
        ("token_use", "refresh"),
        ("sub", "not-a-uuid"),
        ("sid", 123),
        ("jti", ""),
        ("iat", "123"),
        ("iat", True),
        ("nbf", False),
        ("exp", True),
        ("exp", "9999999999"),
        ("exp", 9999999999),
        ("nbf", 0),
    ],
)
def test_access_token_rejects_malformed_or_wrong_scope_claims(claim, value):
    data = payload()
    data[claim] = value
    with pytest.raises(InvalidToken):
        AccessTokens(SECRET).decode(jwt.encode(data, SECRET, algorithm="HS256"))


@pytest.mark.parametrize("algorithm", ["none", "HS384"])
def test_access_token_rejects_unapproved_algorithm(algorithm):
    token = jwt.encode(payload(), "" if algorithm == "none" else SECRET, algorithm=algorithm)
    with pytest.raises(InvalidToken):
        AccessTokens(SECRET).decode(token)


def test_access_token_rejects_expired_or_future_tokens():
    tokens = AccessTokens(SECRET)
    now = datetime.now(UTC)
    for issued in (now - timedelta(hours=1), now + timedelta(minutes=5)):
        with pytest.raises(InvalidToken):
            tokens.decode(tokens.issue(uuid4(), uuid4(), issued))


def test_access_tokens_reject_weak_secret_and_naive_time():
    with pytest.raises(ValueError):
        AccessTokens("short-secret")
    with pytest.raises(ValueError):
        AccessTokens(SECRET).issue(uuid4(), uuid4(), datetime.now())


def test_refresh_tokens_are_opaque_distinct_and_only_digest_is_stored():
    first, second = random_refresh_token(), random_refresh_token()
    assert len(first) == len(second) == 43
    assert first != second
    digest = refresh_digest(first)
    assert digest == hashlib.sha256(first.encode("ascii")).hexdigest()
    assert len(digest) == 64
    assert digest != first


@pytest.mark.parametrize("token", ["a" * 42, "a" * 44, "+" * 43, " " * 43, None, 123])
def test_refresh_digest_rejects_bad_formats(token):
    with pytest.raises(InvalidToken):
        refresh_digest(token)


def test_identity_is_immutable_and_pair_repr_hides_secrets():
    player, session = uuid4(), uuid4()
    identity = AuthIdentity(player, "alice", session)
    with pytest.raises(FrozenInstanceError):
        identity.username = "mallory"
    pair = TokenPair(
        "sensitive-access", "sensitive-refresh", 900, datetime.now(UTC), session, player, "alice"
    )
    assert "sensitive-access" not in repr(pair)
    assert "sensitive-refresh" not in repr(pair)
