"""Auth acceptance tests against committed rows and real PostgreSQL locking."""

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from argon2 import PasswordHasher
from sqlalchemy import func, select, text, update

from cg_backend.auth.application import AuthServices, build_auth_services
from cg_backend.auth.credentials.passwords import PasswordService
from cg_backend.auth.domain import (
    InvalidCredentials,
    InvalidCurrentPassword,
    InvalidRecoveryKey,
    InvalidToken,
    SessionNotFound,
    UsernameTaken,
)
from cg_backend.auth.orm import AuthCredential, AuthSession, RefreshToken
from cg_backend.auth.recovery.keys import recovery_digest
from cg_backend.auth.sessions.tokens import AccessTokens
from cg_backend.config import Settings
from cg_backend.history.queries import MatchHistory
from cg_backend.http.app import create_app
from cg_backend.matches.result import FinalResult
from cg_backend.players.models import Player
from cg_backend.statistics.queries import PlayerStatistics
from tests.support.database import OUTSIDER, PLAYER_A, PLAYER_B, Database, row_counts
from tests.support.results import result

pytestmark = pytest.mark.postgres

SECRET = "acceptance-only-secret-" + "s" * 48
SERVICE_TOKEN = "service-token-" + "s" * 32
PASSWORD = "A correct horse battery 42!"
NEW_PASSWORD = "Another well kept secret 123"


@dataclass
class AuthHarness:
    database: Database
    tokens: AccessTokens
    passwords: PasswordService
    services: AuthServices

    def restart(self):
        return build_auth_services(self.database.sessions, self.tokens, self.passwords)


@pytest.fixture
def auth(database):
    tokens = AccessTokens(SECRET)
    passwords = PasswordService()
    return AuthHarness(
        database, tokens, passwords, build_auth_services(database.sessions, tokens, passwords)
    )


async def counts(database):
    async with database.sessions() as session:
        return {
            table.__tablename__: await session.scalar(select(func.count()).select_from(table))
            for table in (Player, AuthCredential, AuthSession, RefreshToken)
        }


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


async def test_register_commits_fresh_player_argon2_credentials_and_hashed_refresh(auth):
    pair = await auth.services.accounts.register("AliceDemo", PASSWORD)
    identity = await auth.restart().identity.authenticate(pair.access_token)
    assert identity.player_id == pair.player_id
    assert (await auth.restart().sessions.list_sessions(identity))[0].device_name is None
    assert identity.session_id == pair.session_id
    assert identity.username == "alicedemo"
    assert pair.player_id not in {PLAYER_A, PLAYER_B, OUTSIDER}
    assert await counts(auth.database) == {
        "players": 4,
        "auth_credentials": 1,
        "auth_sessions": 1,
        "auth_refresh_tokens": 1,
    }
    async with auth.database.sessions() as session:
        credential = await session.get(AuthCredential, pair.player_id)
        assert credential.username == "alicedemo"
        assert credential.password_hash.startswith("$argon2id$")
        assert PASSWORD not in credential.password_hash
        assert PasswordHasher().verify(credential.password_hash, PASSWORD)
        assert len(pair.recovery_key) == 43
        assert credential.recovery_key_hash == recovery_digest(pair.recovery_key)
        assert (
            credential.recovery_key_hash != hashlib.sha256(pair.recovery_key.encode()).hexdigest()
        )
        refresh = (await session.scalars(select(RefreshToken))).one()
        assert refresh.token_hash == hashlib.sha256(pair.refresh_token.encode()).hexdigest()
        assert refresh.token_hash != pair.refresh_token
        assert refresh.consumed_at is None
    logged_in = await auth.restart().accounts.login("ALICEDEMO", PASSWORD)
    assert logged_in.player_id == pair.player_id
    assert logged_in.session_id != pair.session_id


async def test_recover_keeps_identity_revokes_all_sessions_rotates_key_and_password(auth):
    registration = await auth.services.accounts.register("recoverplayer", PASSWORD)
    phone = await auth.services.accounts.login("recoverplayer", PASSWORD)
    other = await auth.services.accounts.register("otherplayer", PASSWORD)
    counts_before = await counts(auth.database)
    for username, key in (
        ("recoverplayer", other.recovery_key),
        ("missingplayer", registration.recovery_key),
        ("recoverplayer", registration.refresh_token),
    ):
        with pytest.raises(InvalidRecoveryKey, match="Invalid recovery credentials"):
            await auth.services.recovery.recover(username, key, NEW_PASSWORD)
    assert (
        await auth.services.identity.authenticate(phone.access_token)
    ).player_id == registration.player_id
    successor = await auth.services.recovery.recover(
        "RecoverPlayer", registration.recovery_key, NEW_PASSWORD
    )
    assert len(successor) == 43 and successor != registration.recovery_key
    assert await counts(auth.database) == counts_before  # A reset does not create a session.
    for pair in (registration, phone):
        with pytest.raises(InvalidToken):
            await auth.restart().identity.authenticate(pair.access_token)
        with pytest.raises(InvalidToken):
            await auth.restart().tokens.refresh(pair.refresh_token)
    with pytest.raises(InvalidCredentials):
        await auth.restart().accounts.login("recoverplayer", PASSWORD)
    with pytest.raises(InvalidRecoveryKey):
        await auth.restart().recovery.recover("recoverplayer", registration.recovery_key, PASSWORD)
    assert (
        await auth.services.identity.authenticate(other.access_token)
    ).player_id == other.player_id
    fresh = await auth.restart().accounts.login("recoverplayer", NEW_PASSWORD)
    assert fresh.player_id == registration.player_id and fresh.recovery_key is None
    assert await auth.services.recovery.recover("recoverplayer", successor, PASSWORD) != successor


async def test_recovery_migration_preserves_existing_login_and_allows_key_provisioning(auth):
    pair = await auth.services.accounts.register("legacyaccount", PASSWORD)
    await auth.database.migrate("0002_auth", downgrade=True)
    await auth.database.migrate("head")
    identity = await auth.restart().identity.authenticate(pair.access_token)
    assert identity.player_id == pair.player_id
    assert (await auth.restart().sessions.list_sessions(identity))[0].device_name is None
    async with auth.database.sessions() as session:
        assert (await session.get(AuthCredential, identity.player_id)).recovery_key_hash is None
    with pytest.raises(InvalidRecoveryKey):
        await auth.services.recovery.recover(identity.username, pair.recovery_key, NEW_PASSWORD)
    with pytest.raises(InvalidCurrentPassword):
        await auth.services.recovery.replace_recovery_key(identity, NEW_PASSWORD)
    new_key = await auth.restart().recovery.replace_recovery_key(identity, PASSWORD)
    next_key = await auth.restart().recovery.replace_recovery_key(identity, PASSWORD)
    with pytest.raises(InvalidRecoveryKey):
        await auth.services.recovery.recover(identity.username, new_key, NEW_PASSWORD)
    with pytest.raises(InvalidCurrentPassword):
        await auth.services.recovery.replace_recovery_key(identity, NEW_PASSWORD)
    await auth.services.sessions.logout(pair.refresh_token)
    with pytest.raises(InvalidToken):
        await auth.services.recovery.replace_recovery_key(identity, PASSWORD)
    assert await auth.services.recovery.recover(identity.username, next_key, NEW_PASSWORD)


async def test_concurrent_recoveries_using_same_key_commit_only_one_password(auth):
    pair = await auth.services.accounts.register("racekey", PASSWORD)
    passwords = [NEW_PASSWORD, "Different proposed password"]
    outcomes = await asyncio.wait_for(
        asyncio.gather(
            *(
                auth.restart().recovery.recover(pair.username, pair.recovery_key, pw)
                for pw in passwords
            ),
            return_exceptions=True,
        ),
        timeout=20,
    )
    assert sum(isinstance(outcome, InvalidRecoveryKey) for outcome in outcomes) == 1
    for pw, outcome in zip(passwords, outcomes, strict=True):
        if isinstance(outcome, str):
            assert (
                await auth.restart().accounts.login(pair.username, pw)
            ).player_id == pair.player_id
        else:
            with pytest.raises(InvalidCredentials):
                await auth.restart().accounts.login(pair.username, pw)


async def test_old_password_login_finishing_after_recovery_cannot_open_session(auth, monkeypatch):
    pair = await auth.services.accounts.register("racelogin", PASSWORD)
    checked, resume = asyncio.Event(), asyncio.Event()
    verify = auth.passwords.verify

    async def delayed_verify(password, stored_hash):
        result = await verify(password, stored_hash)
        if not checked.is_set():
            checked.set()
            await resume.wait()
        return result

    monkeypatch.setattr(auth.passwords, "verify", delayed_verify)
    login = asyncio.create_task(auth.services.accounts.login(pair.username, PASSWORD))
    try:
        await asyncio.wait_for(checked.wait(), timeout=10)
        await auth.restart().recovery.recover(pair.username, pair.recovery_key, NEW_PASSWORD)
    finally:
        resume.set()
        with pytest.raises(InvalidCredentials):
            await asyncio.wait_for(login, timeout=10)


async def test_wrong_password_and_missing_username_are_indistinguishable(auth):
    await auth.services.accounts.register("alice", PASSWORD)
    with pytest.raises(InvalidCredentials) as wrong:
        await auth.services.accounts.login("alice", "Definitely the wrong password 42!")
    with pytest.raises(InvalidCredentials) as absent:
        await auth.services.accounts.login("doesnotexist", PASSWORD)
    assert str(wrong.value) == str(absent.value)
    assert (await counts(auth.database))["auth_sessions"] == 1


async def test_concurrent_canonical_username_registration_has_no_orphan_player(auth):
    responses = await asyncio.wait_for(
        asyncio.gather(
            auth.services.accounts.register("ConcurrentUser", PASSWORD),
            auth.services.accounts.register("concurrentuser", PASSWORD),
            return_exceptions=True,
        ),
        timeout=30,
    )
    assert sum(isinstance(reply, UsernameTaken) for reply in responses) == 1
    assert sum(not isinstance(reply, BaseException) for reply in responses) == 1
    assert await counts(auth.database) == {
        "players": 4,
        "auth_credentials": 1,
        "auth_sessions": 1,
        "auth_refresh_tokens": 1,
    }


async def test_register_rolls_back_player_credentials_and_session_if_token_issue_fails(
    auth, monkeypatch
):
    before = await counts(auth.database)

    def fail_issue(*_args, **_kwargs):
        raise RuntimeError("Injected access-token signing failure")

    monkeypatch.setattr(auth.tokens, "issue", fail_issue)
    with pytest.raises(RuntimeError, match="Injected access-token signing failure"):
        await auth.services.accounts.register("rollbackuser", PASSWORD)
    assert await counts(auth.database) == before


async def test_rotation_retains_spent_digest_and_replay_revocation_survives_restart(auth):
    first = await auth.services.accounts.register("rotateuser", PASSWORD)
    async with auth.database.sessions() as session:
        original_session = await session.get(AuthSession, first.session_id)
        created_at = original_session.created_at
        expires_at = original_session.expires_at
    second = await auth.restart().tokens.refresh(first.refresh_token)
    assert second.refresh_token != first.refresh_token
    assert second.session_id == first.session_id
    assert second.refresh_expires_at == first.refresh_expires_at
    assert (
        await auth.restart().identity.authenticate(second.access_token)
    ).player_id == first.player_id
    async with auth.database.sessions() as session:
        stored = await session.get(AuthSession, first.session_id)
        assert stored.created_at == created_at
        assert stored.expires_at == expires_at
        spent = await session.get(
            RefreshToken, hashlib.sha256(first.refresh_token.encode()).hexdigest()
        )
        assert spent.consumed_at is not None
        assert await session.scalar(select(func.count()).select_from(RefreshToken)) == 2
    with pytest.raises(InvalidToken):
        await auth.restart().tokens.refresh(first.refresh_token)
    # The 401 must commit its security effect, rather than roll it back with the error.
    restarted = auth.restart()
    with pytest.raises(InvalidToken):
        await restarted.identity.authenticate(second.access_token)
    with pytest.raises(InvalidToken):
        await restarted.tokens.refresh(second.refresh_token)
    async with auth.database.sessions() as session:
        assert (await session.get(AuthSession, first.session_id)).revoked_at is not None


async def test_concurrent_refresh_has_one_winner_and_replay_invalidates_its_successor(auth):
    first = await auth.services.accounts.register("racingrefresh", PASSWORD)
    responses = await asyncio.wait_for(
        asyncio.gather(
            auth.restart().tokens.refresh(first.refresh_token),
            auth.restart().tokens.refresh(first.refresh_token),
            return_exceptions=True,
        ),
        timeout=15,
    )
    assert sum(isinstance(reply, InvalidToken) for reply in responses) == 1
    winners = [reply for reply in responses if not isinstance(reply, BaseException)]
    assert len(winners) == 1
    with pytest.raises(InvalidToken):
        await auth.restart().identity.authenticate(winners[0].access_token)
    with pytest.raises(InvalidToken):
        await auth.restart().tokens.refresh(winners[0].refresh_token)
    with pytest.raises(InvalidToken):
        await auth.restart().tokens.refresh(first.refresh_token)


async def test_logout_is_idempotent_and_immediately_revokes_only_its_session(auth):
    first = await auth.services.accounts.register("logoutuser", PASSWORD)
    other = await auth.services.accounts.login("logoutuser", PASSWORD)
    await auth.services.sessions.logout(first.refresh_token)
    await auth.restart().sessions.logout(first.refresh_token)
    await auth.restart().sessions.logout("an-unknown-opaque-refresh-token-" + "x" * 48)
    with pytest.raises(InvalidToken):
        await auth.restart().identity.authenticate(first.access_token)
    with pytest.raises(InvalidToken):
        await auth.restart().tokens.refresh(first.refresh_token)
    assert (
        await auth.restart().identity.authenticate(other.access_token)
    ).session_id == other.session_id


async def test_session_inventory_revoke_ownership_and_logout_all(auth):
    first = await auth.services.accounts.register("sessionsuser", PASSWORD, "Рабочий ПК")
    second = await auth.services.accounts.login("sessionsuser", PASSWORD, "Рабочий ПК")
    stranger = await auth.services.accounts.register("stranger", PASSWORD)
    identity = await auth.services.identity.authenticate(first.access_token)
    inventory = await auth.services.sessions.list_sessions(identity)
    assert {item.session_id for item in inventory} == {first.session_id, second.session_id}
    assert {item.session_id for item in inventory if item.current} == {first.session_id}
    assert {item.device_name for item in inventory} == {"Рабочий ПК"}
    with pytest.raises(SessionNotFound):
        await auth.services.sessions.revoke_session(identity, stranger.session_id)
    with pytest.raises(SessionNotFound):
        await auth.services.sessions.revoke_session(identity, uuid4())
    await auth.services.sessions.revoke_session(identity, second.session_id)
    with pytest.raises(InvalidToken):
        await auth.restart().identity.authenticate(second.access_token)
    with pytest.raises(InvalidToken):
        await auth.restart().tokens.refresh(second.refresh_token)
    third = await auth.services.accounts.login("sessionsuser", PASSWORD)
    await auth.services.sessions.logout_all(identity)
    for pair in (first, third):
        with pytest.raises(InvalidToken):
            await auth.restart().identity.authenticate(pair.access_token)
        with pytest.raises(InvalidToken):
            await auth.restart().tokens.refresh(pair.refresh_token)
    assert (
        await auth.restart().identity.authenticate(stranger.access_token)
    ).player_id == stranger.player_id
    # Logging in after logout-all creates a usable new session.
    replacement = await auth.services.accounts.login("sessionsuser", PASSWORD)
    assert (
        await auth.restart().identity.authenticate(replacement.access_token)
    ).player_id == first.player_id


async def test_logout_all_waits_for_in_progress_login_then_revokes_its_new_session(
    auth, monkeypatch
):
    first = await auth.services.accounts.register("globalracing", PASSWORD)
    identity = await auth.services.identity.authenticate(first.access_token)
    reached_creation = asyncio.Event()
    release_creation = asyncio.Event()
    new_session = auth.services.accounts.issuer.issue

    async def paused_creation(session, credential, device_name):
        # Login has verified the password and must already hold the account lock.
        reached_creation.set()
        await release_creation.wait()
        return await new_session(session, credential, device_name)

    monkeypatch.setattr(auth.services.accounts.issuer, "issue", paused_creation)
    login = asyncio.create_task(auth.services.accounts.login("globalracing", PASSWORD))
    logout_all = None
    try:
        await asyncio.wait_for(reached_creation.wait(), timeout=10)
        logout_all = asyncio.create_task(auth.restart().sessions.logout_all(identity))
        # Without the common credential lock, logout-all would finish while
        # session creation is paused and leave the new login alive afterward.
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(logout_all), timeout=0.25)
    finally:
        release_creation.set()
        tasks = [login] + ([logout_all] if logout_all is not None else [])
        outcomes = await asyncio.wait_for(asyncio.gather(*tasks), timeout=15)
    created = outcomes[0]
    with pytest.raises(InvalidToken):
        await auth.restart().identity.authenticate(created.access_token)
    with pytest.raises(InvalidToken):
        await auth.restart().tokens.refresh(created.refresh_token)


async def test_expired_refresh_and_absolute_session_expiry_are_checked_in_database(auth):
    pair = await auth.services.accounts.register("expiryuser", PASSWORD)
    old = datetime.now(UTC) - timedelta(days=31)
    expired = datetime.now(UTC) - timedelta(days=1)
    async with auth.database.sessions() as session, session.begin():
        await session.execute(
            update(RefreshToken)
            .where(RefreshToken.session_id == pair.session_id)
            .values(created_at=old, expires_at=expired)
        )
    with pytest.raises(InvalidToken):
        await auth.restart().tokens.refresh(pair.refresh_token)
    # A fresh access JWT cannot keep an absolutely expired session alive.
    async with auth.database.sessions() as session, session.begin():
        await session.execute(
            update(AuthSession)
            .where(AuthSession.session_id == pair.session_id)
            .values(created_at=old, last_used_at=old, expires_at=expired)
        )
    with pytest.raises(InvalidToken):
        await auth.restart().identity.authenticate(pair.access_token)


async def test_access_signature_alone_cannot_authenticate_expired_or_missing_session(auth):
    pair = await auth.services.accounts.register("jwtuser", PASSWORD)
    expired = AccessTokens(SECRET, ttl_seconds=1).issue(
        pair.player_id, pair.session_id, datetime.now(UTC) - timedelta(minutes=2)
    )
    with pytest.raises(InvalidToken):
        await auth.services.identity.authenticate(expired)
    unknown_session = auth.tokens.issue(pair.player_id, uuid4(), datetime.now(UTC))
    with pytest.raises(InvalidToken):
        await auth.services.identity.authenticate(unknown_session)
    mismatched_player = auth.tokens.issue(uuid4(), pair.session_id, datetime.now(UTC))
    with pytest.raises(InvalidToken):
        await auth.services.identity.authenticate(mismatched_player)


async def test_new_account_cannot_claim_bootstrap_player_history(auth):
    historic = result()
    await auth.database.recorder.submit(historic)
    pair = await auth.services.accounts.register("newaccount", PASSWORD)
    identity = await auth.restart().identity.authenticate(pair.access_token)
    assert identity.player_id not in {PLAYER_A, PLAYER_B, OUTSIDER}
    assert await auth.database.history.history(identity.player_id, 20, 0) == []
    assert await auth.database.history.details(identity.player_id, historic.match_id) is None
    assert (await auth.database.statistics.stats(identity.player_id))["matches"] == 0
    own = historic.model_dump(mode="json")
    own["match_id"] = str(uuid4())
    own["players"][0]["player_id"] = str(identity.player_id)
    own_match = FinalResult.model_validate(own)
    await auth.database.recorder.submit(own_match)
    assert await auth.database.history.details(identity.player_id, own_match.match_id) == (
        own_match.canonical_payload()
    )
    assert (await auth.database.statistics.stats(PLAYER_A))["matches"] == 1


async def test_auth_migration_round_trip_preserves_existing_match_facts(database):
    await database.migrate("0001_initial", downgrade=True)
    historic = result(complete=True)
    await database.recorder.submit(historic)
    before_stats = await database.statistics.stats(PLAYER_A)
    before_history = await database.history.history(PLAYER_A, 20, 0)
    before_rows = await row_counts(database)
    await database.migrate("head")
    services = build_auth_services(database.sessions, AccessTokens(SECRET), PasswordService())
    account = await services.accounts.register("migratedaccount", PASSWORD)
    assert (
        await database.history.details(PLAYER_A, historic.match_id) == historic.canonical_payload()
    )
    await database.migrate("0001_initial", downgrade=True)
    history = MatchHistory(database.sessions)
    statistics = PlayerStatistics(database.sessions)
    assert await statistics.stats(PLAYER_A) == before_stats
    assert await history.history(PLAYER_A, 20, 0) == before_history
    assert await history.details(PLAYER_A, historic.match_id) == historic.canonical_payload()
    assert await row_counts(database) == before_rows
    async with database.engine.connect() as connection:
        assert await connection.scalar(text("SELECT version_num FROM alembic_version")) == (
            "0001_initial"
        )
        assert await connection.scalar(text("SELECT to_regclass('auth_credentials')")) is None
        assert await connection.scalar(text("SELECT to_regclass('auth_sessions')")) is None
        assert await connection.scalar(text("SELECT to_regclass('auth_refresh_tokens')")) is None
    async with database.sessions() as session:
        assert await session.get(Player, account.player_id) is not None
    await database.migrate("head")
    assert await history.details(PLAYER_A, historic.match_id) == historic.canonical_payload()
    assert await row_counts(database) == before_rows


async def test_http_account_lifecycle_and_history_use_real_persisted_auth(auth):
    settings = Settings(
        database_url="postgresql+asyncpg://unused@localhost/test",
        service_token=SERVICE_TOKEN,
        auth_jwt_secret=SECRET,
        allow_insecure_local=True,
    )

    async def ready():
        return True

    app = create_app(
        history=auth.database.history,
        statistics=auth.database.statistics,
        settings=settings,
        readiness=ready,
        auth=auth.services,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        registration = await client.post(
            "/v1/auth/register",
            json={"username": "HttpUser", "password": PASSWORD, "device_name": " Windows (ПК) "},
        )
        assert registration.status_code == 201
        first = registration.json()
        assert first["username"] == "httpuser"
        assert first["token_type"] == "bearer"
        assert UUID(first["player_id"]) not in {PLAYER_A, PLAYER_B, OUTSIDER}
        assert PASSWORD not in registration.text and "argon2" not in registration.text
        injected_id = await client.post(
            "/v1/auth/register",
            json={"username": "claimhistory", "password": PASSWORD, "player_id": str(PLAYER_A)},
        )
        assert injected_id.status_code == 422
        wrong = await client.post(
            "/v1/auth/login", json={"username": "httpuser", "password": "Wrong password 42!"}
        )
        missing = await client.post(
            "/v1/auth/login", json={"username": "missinguser", "password": PASSWORD}
        )
        assert wrong.status_code == missing.status_code == 401
        assert wrong.json() == missing.json()
        login = await client.post(
            "/v1/auth/login",
            json={"username": "HTTPUSER", "password": PASSWORD, "device_name": "Ноутбук"},
        )
        assert login.status_code == 200
        second = login.json()
        headers = bearer(first["access_token"])
        me = await client.get("/v1/me", headers=headers)
        assert me.status_code == 200
        assert me.json() == {
            "player_id": first["player_id"],
            "username": "httpuser",
            "session_id": first["session_id"],
            "auth_method": "password",
        }
        assert PASSWORD not in me.text and "argon2" not in me.text
        assert (await client.get("/v1/me/matches", headers=headers)).json() == []
        assert (await client.get("/v1/me/stats", headers=headers)).json()["matches"] == 0
        inventory = await client.get("/v1/auth/sessions", headers=headers)
        assert inventory.status_code == 200
        assert {item["session_id"]: item["device_name"] for item in inventory.json()} == {
            first["session_id"]: "Windows (ПК)",
            second["session_id"]: "Ноутбук",
        }
        assert PASSWORD not in inventory.text and "argon2" not in inventory.text
        assert "refresh_token" not in inventory.text and "access_token" not in inventory.text
        revoked = await client.delete(f"/v1/auth/sessions/{second['session_id']}", headers=headers)
        assert revoked.status_code == 204 and revoked.content == b""
        assert (
            await client.get("/v1/me", headers=bearer(second["access_token"]))
        ).status_code == 401
        rotation = await client.post(
            "/v1/auth/refresh", json={"refresh_token": first["refresh_token"]}
        )
        assert rotation.status_code == 200
        rotated = rotation.json()
        assert rotated["refresh_token"] != first["refresh_token"]
        active = await client.get("/v1/auth/sessions", headers=bearer(rotated["access_token"]))
        assert [(row["device_name"], row["current"]) for row in active.json()] == [
            ("Windows (ПК)", True)
        ]
        logout = await client.post(
            "/v1/auth/logout", json={"refresh_token": rotated["refresh_token"]}
        )
        assert logout.status_code == 204 and logout.content == b""
        assert (
            await client.get("/v1/me", headers=bearer(rotated["access_token"]))
        ).status_code == 401
        assert (await client.get("/v1/me/matches", headers=headers)).status_code == 401
        repeat_logout = await client.post(
            "/v1/auth/logout", json={"refresh_token": rotated["refresh_token"]}
        )
        assert repeat_logout.status_code == 204
        fresh = await client.post(
            "/v1/auth/login", json={"username": "httpuser", "password": PASSWORD}
        )
        fresh_headers = bearer(fresh.json()["access_token"])
        assert (await client.post("/v1/auth/logout-all", headers=fresh_headers)).status_code == 204
        assert (await client.get("/v1/me/stats", headers=fresh_headers)).status_code == 401
