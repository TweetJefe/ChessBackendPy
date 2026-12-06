"""Real PostgreSQL social flows, including authorization and simultaneous actions."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from cg_backend.auth.application import build_auth_services
from cg_backend.auth.credentials.passwords import PasswordService
from cg_backend.auth.http import authentication_dependency
from cg_backend.auth.sessions.tokens import AccessTokens
from cg_backend.http.app import create_app
from cg_backend.social.errors import SocialError
from cg_backend.social.friends.service import FriendshipService
from cg_backend.social.invitations.service import JOIN_WINDOW, InvitationService
from cg_backend.social.presence.service import PRESENCE_TTL, PresenceService
from cg_backend.social.router import create_social_router
from cg_backend.social.snapshot import SocialSnapshotQuery
from tests.support.http import account_settings, ready

pytestmark = pytest.mark.postgres
PASSWORD = "social test password 42"


@dataclass
class Clock:
    now: datetime

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock():
    return Clock(datetime.now(UTC))


@pytest.fixture
def friends(database, clock):
    return FriendshipService(database.sessions, clock)


@pytest.fixture
def invitations(database, clock):
    return InvitationService(database.sessions, clock)


@pytest.fixture
def presence(database, clock):
    return PresenceService(database.sessions, clock)


@pytest.fixture
def snapshots(database, clock):
    return SocialSnapshotQuery(database.sessions, clock)


@pytest.fixture
def auth(database):
    return build_auth_services(
        database.sessions, AccessTokens("test-social-" + "a" * 48), PasswordService()
    )


@pytest.fixture
async def accounts(auth):
    accounts = []
    for name in ("alphaplayer", "betaplayer", "thirdplayer"):
        tokens = await auth.accounts.register(name, PASSWORD)
        accounts.append((await auth.identity.authenticate(tokens.access_token), tokens))
    return accounts


async def make_friends(friends, snapshots, first, second):
    await friends.request_friend(first, second.username)
    inbound = (await snapshots.snapshot(second)).friend_requests
    request = next(request for request in inbound if request.player_id == first.player_id)
    assert request.direction == "incoming"
    await friends.decide_request(second, request.id, accept=True)


async def test_friend_lifecycle_cooldown_and_scope(friends, snapshots, accounts, clock):
    (a, _), (b, _), (outsider, _) = accounts
    with pytest.raises(SocialError, match="self_not_allowed"):
        await friends.request_friend(a, a.username.upper())
    with pytest.raises(SocialError, match="player_not_found"):
        await friends.request_friend(a, "unknown_user")
    await asyncio.gather(*(friends.request_friend(a, b.username.upper()) for _ in range(3)))
    (request,) = (await snapshots.snapshot(a)).friend_requests
    assert request.direction == "outgoing"
    assert (await snapshots.snapshot(outsider)).friend_requests == []
    with pytest.raises(SocialError, match="request_not_found"):
        await friends.decide_request(outsider, request.id, accept=False)
    with pytest.raises(SocialError, match="request_not_found"):
        await friends.decide_request(a, request.id, accept=True)
    await friends.decide_request(b, request.id, accept=False)
    assert not (await snapshots.snapshot(a)).friend_requests
    with pytest.raises(SocialError, match="retry_later"):
        await friends.request_friend(a, b.username)
    clock.now += timedelta(seconds=31)
    await friends.request_friend(a, b.username)
    with pytest.raises(SocialError, match="request_not_found"):
        await friends.decide_request(b, request.id, accept=True)
    await friends.request_friend(b, a.username)
    assert [(p.player_id, p.status) for p in (await snapshots.snapshot(a)).friends] == [
        (b.player_id, "offline")
    ]
    await friends.remove_friend(b, a.player_id)
    assert not (await snapshots.snapshot(a)).friends
    assert not (await snapshots.snapshot(b)).friends


async def test_crossed_requests_create_one_mutual_friendship(friends, snapshots, accounts):
    (a, _), (b, _), _ = accounts
    await asyncio.gather(
        friends.request_friend(a, b.username),
        friends.request_friend(b, a.username),
    )
    for owner, friend in ((a, b), (b, a)):
        state = await snapshots.snapshot(owner)
        assert [p.player_id for p in state.friends] == [friend.player_id]
        assert not state.friend_requests


async def test_presence_aggregates_devices_excludes_revoked_and_times_out(
    friends, presence, snapshots, auth, accounts, clock
):
    (a, _), (b, b_tokens), (stranger, _) = accounts
    await make_friends(friends, snapshots, a, b)
    other_device = await auth.accounts.login(b.username, PASSWORD)
    b2 = await auth.identity.authenticate(other_device.access_token)

    async def shown():
        return (await snapshots.snapshot(a)).friends[0].status

    await presence.heartbeat(b, "online")
    await presence.heartbeat(b2, "away")
    assert await shown() == "online"
    assert (await snapshots.snapshot(stranger)).friends == []
    await auth.sessions.logout(b_tokens.refresh_token)
    assert await shown() == "away"
    clock.now += PRESENCE_TTL
    assert await shown() == "offline"
    await presence.heartbeat(b2, "online")
    assert await shown() == "online"


async def test_invite_decisions_are_private_and_bound_to_current_pair(
    friends, invitations, snapshots, accounts, clock
):
    (a, _), (b, _), (outsider, _) = accounts
    with pytest.raises(SocialError, match="not_friends"):
        await invitations.invite(a, b.player_id)
    await make_friends(friends, snapshots, a, b)
    await asyncio.gather(*(invitations.invite(a, b.player_id) for _ in range(3)))
    (incoming,) = (await snapshots.snapshot(b)).match_invites
    assert incoming.status == "pending" and incoming.direction == "incoming"
    assert not (await snapshots.snapshot(outsider)).match_invites
    with pytest.raises(SocialError, match="invite_not_found"):
        await invitations.decide_invite(a, incoming.id, accept=True)
    with pytest.raises(SocialError, match="invite_not_found"):
        await invitations.decide_invite(outsider, incoming.id, accept=True)
    with pytest.raises(SocialError, match="invite_not_accepted"):
        await invitations.authorize_invite(a, incoming.id)
    await invitations.decide_invite(b, incoming.id, accept=False)
    with pytest.raises(SocialError, match="retry_later"):
        await invitations.invite(a, b.player_id)
    clock.now += timedelta(seconds=15)
    await invitations.invite(a, b.player_id)
    (fresh,) = (await snapshots.snapshot(b)).match_invites
    assert fresh.id != incoming.id
    await invitations.decide_invite(b, fresh.id, accept=True)
    for player in (a, b):
        assert (await snapshots.snapshot(player)).match_invites[0].status == "accepted"
        assert await invitations.authorize_invite(player, fresh.id) == (
            a.player_id,
            b.player_id,
            clock.now + JOIN_WINDOW,
        )
    with pytest.raises(SocialError, match="invite_not_found"):
        await invitations.authorize_invite(outsider, fresh.id)
    await invitations.decide_invite(a, fresh.id, accept=False)
    await invitations.invite(a, b.player_id)
    (rematch,) = (await snapshots.snapshot(b)).match_invites
    await invitations.decide_invite(b, rematch.id, accept=True)
    clock.now += JOIN_WINDOW
    with pytest.raises(SocialError, match="invite_expired"):
        await invitations.authorize_invite(a, rematch.id)
    assert not (await snapshots.snapshot(a)).match_invites
    await invitations.invite(a, b.player_id)
    (pending,) = (await snapshots.snapshot(b)).match_invites
    clock.now = pending.expires_at
    with pytest.raises(SocialError, match="invite_expired"):
        await invitations.decide_invite(b, pending.id, accept=True)
    await friends.remove_friend(b, a.player_id)
    assert not (await snapshots.snapshot(a)).match_invites
    with pytest.raises(SocialError, match="invite_not_found"):
        await invitations.authorize_invite(b, pending.id)


async def test_competing_accepts_only_reserve_one_pair(friends, invitations, snapshots, accounts):
    (a, _), (b, _), (c, _) = accounts
    await make_friends(friends, snapshots, a, b)
    await make_friends(friends, snapshots, c, b)
    await asyncio.gather(invitations.invite(a, b.player_id), invitations.invite(c, b.player_id))
    proposals = (await snapshots.snapshot(b)).match_invites
    outcomes = await asyncio.gather(
        *(invitations.decide_invite(b, invitation.id, accept=True) for invitation in proposals),
        return_exceptions=True,
    )
    assert outcomes.count(None) == 1
    assert [exc.code for exc in outcomes if isinstance(exc, SocialError)] == ["player_busy"]
    state = await snapshots.snapshot(b)
    assert sum(invitation.status == "accepted" for invitation in state.match_invites) == 1


async def test_http_friend_flow_requires_jwt_and_returns_only_scoped_data(
    friends, presence, invitations, snapshots, auth, accounts, database
):
    (a, ta), (b, tb), (_, tc) = accounts
    app = create_app(
        history=database.history,
        statistics=database.statistics,
        settings=account_settings(),
        readiness=ready,
        auth=auth,
        social_router=create_social_router(
            friends, presence, invitations, snapshots, authentication_dependency(auth.identity)
        ),
        invitations=invitations,
    )
    ha, hb, hc = ({"Authorization": "Bearer " + t.access_token} for t in (ta, tb, tc))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as api:
        assert (await api.get("/v1/social")).status_code == 401
        path = "/v1/social/friend-requests"
        assert (await api.post(path, headers=ha, json={"username": b.username})).status_code == 204
        snapshot = await api.get("/v1/social", headers=hb)
        assert snapshot.headers["cache-control"] == "no-store"
        (request,) = snapshot.json()["friend_requests"]
        assert request["player_id"] == str(a.player_id)
        action = f"{path}/{request['id']}/accept"
        assert (await api.post(action, headers=hc)).status_code == 404
        assert (await api.post(action, headers=hb)).status_code == 204
        url = "/v1/social/presence"
        assert (await api.put(url, headers=hb, json={"status": "online"})).status_code == 204
        assert (await api.put(url, headers=hb, json={"status": "potato"})).status_code == 422
        (friend,) = (await api.get("/v1/social", headers=ha)).json()["friends"]
        assert friend == {"player_id": str(b.player_id), "username": b.username, "status": "online"}
        invites = "/v1/social/match-invites"
        assert (
            await api.post(invites, headers=ha, json={"player_id": str(b.player_id)})
        ).status_code == 204
        (invitation,) = (await api.get("/v1/social", headers=hb)).json()["match_invites"]
        assert (
            await api.post(f"{invites}/{invitation['id']}/accept", headers=hb)
        ).status_code == 204
        assert (await api.delete(f"{invites}/{invitation['id']}", headers=ha)).status_code == 204
        assert (
            await api.delete(f"/v1/social/friends/{b.player_id}", headers=ha)
        ).status_code == 204
        assert (await api.get("/v1/social", headers=hb)).json()["friends"] == []
