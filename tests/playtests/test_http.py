from types import SimpleNamespace

import httpx
import pytest

from cg_backend.http.app import create_app
from cg_backend.playtests.client import PlaytestError
from cg_backend.playtests.router import PlaytestRequest, create_playtest_router
from tests.support.auth import PAIR
from tests.support.http import account_settings


async def ready():
    return True


async def test_playtest_entry_returns_existing_token_contract_and_sanitizes_errors():
    calls = []

    async def sign_in(code, attempt, device):
        calls.append((code, attempt, device))
        if code.startswith("CL"):
            raise PlaytestError("code_already_used", 409)
        return PAIR

    app = create_app(
        history=None,
        statistics=None,
        settings=account_settings(),
        readiness=ready,
        playtest_router=create_playtest_router(SimpleNamespace(sign_in=sign_in)),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        body = {"code": "CG" + "A" * 32, "attempt_secret": "a" * 43, "device_name": "PC"}
        reply = await client.post("/v1/auth/playtest", json=body)
        assert reply.status_code == 200 and reply.json()["player_id"] == str(PAIR.player_id)
        assert reply.headers["Cache-Control"] == "no-store"
        assert calls == [(body["code"], body["attempt_secret"], "PC")]
        assert body["code"] not in repr(PlaytestRequest(**body))
        reply = await client.post("/v1/auth/playtest", json={**body, "code": "CL" + "A" * 32})
        assert reply.status_code == 409 and reply.json() == {"detail": "code_already_used"}
        reply = await client.post("/v1/auth/playtest", json={**body, "unexpected": body["code"]})
        assert reply.status_code == 422 and body["code"] not in reply.text


@pytest.mark.parametrize(
    "overrides",
    [
        {"playtest_access_url": "https://access.example"},
        {"playtest_api_token": "p" * 32},
        {"playtest_access_url": "http://remote.example", "playtest_api_token": "p" * 32},
        {"playtest_access_url": "https://access.example", "playtest_api_token": "short"},
        {"playtest_access_url": "https://u:p@access.example", "playtest_api_token": "p" * 32},
    ],
)
def test_playtest_bridge_configuration_rejects_incomplete_or_unsafe_settings(overrides):
    with pytest.raises(ValueError):
        account_settings(**overrides)
