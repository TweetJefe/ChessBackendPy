from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from cg_backend.auth.application import build_auth_services
from cg_backend.auth.credentials.passwords import PasswordService
from cg_backend.auth.domain import InvalidCredentials, InvalidToken
from cg_backend.auth.orm import AuthCredential, AuthSession
from cg_backend.auth.sessions.issuance import SessionIssuer
from cg_backend.auth.sessions.tokens import AccessTokens
from cg_backend.database.readiness import DatabaseReadiness
from cg_backend.playtests.client import PlaytestGrant
from cg_backend.playtests.models import PlaytestAccount
from cg_backend.playtests.service import PlaytestSignIn

pytestmark = pytest.mark.postgres


async def test_external_profile_refresh_recovery_and_end_of_playtest(database):
    tokens = AccessTokens("j" * 32)
    auth = build_auth_services(database.sessions, tokens, PasswordService())
    grant = PlaytestGrant(
        uuid4(), "alpha", datetime.now(UTC).replace(microsecond=0) + timedelta(hours=1)
    )

    async def redeem(*args):
        return grant

    signin = PlaytestSignIn(
        database.sessions, SessionIssuer(tokens, 86400), SimpleNamespace(redeem=redeem)
    )
    pair = await signin.sign_in("key", "attempt", "Windows")
    identity = await auth.identity.authenticate(pair.access_token)
    assert identity.player_id == grant.player_id
    assert identity.auth_method == pair.auth_method == "playtest"
    assert pair.refresh_expires_at == grant.ends_at
    rotated = await auth.tokens.refresh(pair.refresh_token)
    assert rotated.player_id == pair.player_id
    assert rotated.auth_method == "playtest"
    await auth.sessions.logout(rotated.refresh_token)
    with pytest.raises(InvalidToken):
        await auth.identity.authenticate(rotated.access_token)
    recovered = await signin.sign_in("login-code", "new-attempt", "Other PC")
    assert recovered.player_id == pair.player_id
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(PlaytestAccount)) == 1
        credential = await session.get(AuthCredential, pair.player_id)
        assert credential.password_hash is None
    with pytest.raises(InvalidCredentials):
        await auth.accounts.login(pair.username, "arbitrary-password")
    async with database.sessions() as session, session.begin():
        login = await session.get(AuthSession, recovered.session_id)
        login.created_at = datetime.now(UTC) - timedelta(hours=2)
        login.last_used_at = login.created_at
        login.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(InvalidToken):
        await auth.identity.authenticate(recovered.access_token)
    with pytest.raises(InvalidToken):
        await auth.tokens.refresh(recovered.refresh_token)


async def test_password_auth_remains_available_with_playtest_schema(database):
    assert await DatabaseReadiness(database.engine)()
    auth = build_auth_services(database.sessions, AccessTokens("j" * 32), PasswordService())
    pair = await auth.accounts.register("regular", "long-enough-password")
    signed_in = await auth.accounts.login("regular", "long-enough-password")
    assert pair.player_id == signed_in.player_id
