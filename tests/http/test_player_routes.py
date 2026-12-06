"""Player-scoped HTTP queries and backend health probes."""

import httpx
import pytest

from cg_backend.http.app import create_app
from tests.support.legacy import MATCH, PLAYER_TOKEN, SERVICE_TOKEN, WHITE, legacy_settings


class FakePlayerQueries:
    def __init__(self):
        self.reads = []
        self.match = {"match_id": str(MATCH)}

    async def history(self, player_id, limit, offset):
        self.reads.append(("history", player_id, limit, offset))
        return [self.match]

    async def details(self, player_id, match_id):
        self.reads.append(("details", player_id, match_id))
        return self.match

    async def stats(self, player_id):
        self.reads.append(("stats", player_id))
        return {"player_id": str(player_id), "matches": 1, "wins": 1}


@pytest.fixture
async def http_client():
    service = FakePlayerQueries()
    readiness_state = {"healthy": True}

    async def readiness():
        return readiness_state["healthy"]

    app = create_app(
        history=service, statistics=service, settings=legacy_settings(), readiness=readiness
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client, service, readiness_state


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/v1/me/matches", f"/v1/me/matches/{MATCH}", "/v1/me/stats"])
async def test_http_requires_player_credential_for_every_history_route(http_client, path):
    client, service, _ = http_client
    assert (await client.get(path)).status_code == 401
    reply = await client.get(path, headers={"Authorization": f"Bearer {SERVICE_TOKEN}"})
    assert reply.status_code == 401
    assert service.reads == []


@pytest.mark.asyncio
async def test_http_uses_token_identity_and_bounds_pagination(http_client):
    client, service, _ = http_client
    headers = {"Authorization": f"Bearer {PLAYER_TOKEN}"}
    reply = await client.get("/v1/me/matches?limit=7&offset=2", headers=headers)
    assert reply.status_code == 200
    assert service.reads[-1] == ("history", WHITE, 7, 2)
    reply = await client.get(f"/v1/me/matches/{MATCH}", headers=headers)
    assert reply.status_code == 200
    assert service.reads[-1] == ("details", WHITE, MATCH)
    reply = await client.get("/v1/me/stats", headers=headers)
    assert reply.json()["player_id"] == str(WHITE)
    for query in ("limit=0", "limit=101", "offset=-1", "offset=100001"):
        assert (await client.get(f"/v1/me/matches?{query}", headers=headers)).status_code == 422


@pytest.mark.asyncio
async def test_http_hides_missing_or_other_players_match(http_client):
    client, service, _ = http_client
    service.match = None
    reply = await client.get(
        f"/v1/me/matches/{MATCH}",
        headers={"Authorization": f"Bearer {PLAYER_TOKEN}"},
    )
    assert reply.status_code == 404
    assert service.reads == [("details", WHITE, MATCH)]


@pytest.mark.asyncio
async def test_health_separates_liveness_from_database_readiness(http_client):
    client, _, state = http_client
    assert (await client.get("/health/live")).status_code == 200
    assert (await client.get("/health/ready")).status_code == 200
    state["healthy"] = False
    assert (await client.get("/health/ready")).status_code == 503
    assert (await client.get("/health/live")).status_code == 200


@pytest.mark.asyncio
async def test_http_nonascii_authorization_is_rejected_without_internal_error(http_client):
    client, service, _ = http_client
    reply = await client.get(
        "/v1/me/matches",
        headers=[(b"authorization", b"Bearer \xe9" + b"x" * 32)],
    )
    assert reply.status_code == 401
    assert service.reads == []
