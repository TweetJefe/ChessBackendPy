from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import func, select

from cg_backend.auth.application import build_auth_services
from cg_backend.auth.credentials.passwords import PasswordService
from cg_backend.auth.orm import AuthCredential
from cg_backend.auth.sessions.issuance import SessionIssuer
from cg_backend.auth.sessions.tokens import AccessTokens
from cg_backend.http.app import create_app
from cg_backend.playtests.client import PlaytestGrant
from cg_backend.playtests.models import PlaytestAccount
from cg_backend.playtests.participants import PlaytestParticipants
from cg_backend.playtests.router import create_playtest_router
from cg_backend.playtests.service import PlaytestSignIn
from tests.support.http import account_settings, ready

pytestmark = pytest.mark.postgres


async def test_nickname_reservation_conflicts_and_one_profile_for_two_waves(database):
    tokens = AccessTokens("j" * 32)
    auth = build_auth_services(database.sessions, tokens, PasswordService())
    await auth.accounts.register("occupied", "long-enough-password")
    player_id = uuid4()
    grant = PlaytestGrant(
        player_id, "wave-2", datetime.now(UTC).replace(microsecond=0) + timedelta(hours=1), "shadow"
    )

    async def redeem(*args):
        return grant

    signin = PlaytestSignIn(
        database.sessions, SessionIssuer(tokens, 86400), SimpleNamespace(redeem=redeem)
    )
    app = create_app(
        history=database.history,
        statistics=database.statistics,
        settings=account_settings(),
        readiness=ready,
        auth=auth,
        playtest_router=create_playtest_router(
            signin,
            participants=PlaytestParticipants(database.sessions),
            api_token="p" * 32,
        ),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://platform"
    ) as client:
        body = {"player_id": str(player_id), "username": "shadow"}
        auth_headers = {"Authorization": "Bearer " + "p" * 32}
        route = "/v1/auth/playtest-participant"
        assert (await client.post(route, json=body)).status_code == 401
        assert (
            await client.post(
                route,
                headers=auth_headers,
                json={
                    **body,
                    "username": "occupied",
                },
            )
        ).status_code == 409
        for _ in range(2):
            assert (await client.post(route, json=body, headers=auth_headers)).status_code == 204
        first = await signin.sign_in("key", "attempt")
        grant = PlaytestGrant(player_id, "wave-3", grant.ends_at, "shadow")
        second = await signin.sign_in("another-key", "another-attempt")
        assert first.username == second.username == "shadow"
        assert first.player_id == second.player_id
        async with database.sessions() as session:
            assert await session.scalar(select(func.count()).select_from(PlaytestAccount)) == 2
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(AuthCredential)
                    .where(
                        AuthCredential.player_id == player_id,
                    )
                )
                == 1
            )
