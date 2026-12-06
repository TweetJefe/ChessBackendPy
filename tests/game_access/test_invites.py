"""Use the native game websocket and its persistent rooms for invitations."""

import os
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from cg_backend.auth.domain import AuthIdentity
from cg_backend.game_access.launcher import factory
from cg_backend.game_access.matchmaking.claims import MatchClaims
from cg_backend.game_access.tickets.issuer import GameTicketService
from cg_backend.game_access.tickets.models import InvitedPlayer


def command(kind, payload=None, **extra):
    return {
        "protocol_version": 1,
        "type": kind,
        "request_id": str(uuid4()),
        "payload": payload or {},
        **extra,
    }


def test_reconcile_crash_on_either_side_of_native_room_checkpoint(tmp_path):
    claims = MatchClaims(tmp_path)
    deadline = int(datetime.now(UTC).timestamp()) + 180
    principal = InvitedPlayer(str(uuid4()), str(uuid4()), str(uuid4()), deadline)
    old, new = str(uuid4()), str(uuid4())
    assert claims.reserve(principal, old)
    claims.recover({principal.player_id: old, principal.peer_id: old})
    assert claims.lookup(principal.invite_id) is None
    assert claims.reserve(principal, old)
    claims.recover({principal.player_id: new, principal.peer_id: new})
    assert claims.lookup(principal.invite_id) == (new,)
    assert not claims.reserve(principal, old)


def test_invited_pair_while_stranger_waits_recovery_and_no_replay(monkeypatch, tmp_path):
    source = os.getenv("TEST_GAME_SERVER_SOURCE")
    if not source:
        pytest.skip("Set TEST_GAME_SERVER_SOURCE to exercise the real game")
    key = Ed25519PrivateKey.generate()
    public = tmp_path / "key.pem"
    public.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    for name, value in {
        "GAME_SERVER_SOURCE": source,
        "GAME_DATA_DIRECTORY": str(tmp_path / "state"),
        "GAME_TICKET_PUBLIC_KEY": str(public),
        "GAME_BEHIND_PROXY": "true",
        "MOBACHESS_GAME_SETUP": "ordinary",
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("MOBACHESS_BACKEND_TARGET", "MOBACHESS_BACKEND_TOKEN_FILE"):
        monkeypatch.delenv(name, raising=False)

    issuer = GameTicketService(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
        audience="mobachess-local",
        server_url="wss://localhost/ws",
    )
    alice, bob, outsider, opponent = [
        AuthIdentity(uuid4(), n, uuid4()) for n in ("alice", "bob", "outsider", "opponent")
    ]
    invite = uuid4()
    deadline = datetime.now(UTC) + timedelta(minutes=3)

    def signed(who, peer=None, invitation=invite):
        grant = (
            {}
            if peer is None
            else dict(invite_id=invitation, peer_id=peer.player_id, join_until=deadline)
        )
        return issuer.issue(who, **grant).ticket

    def authenticate(stack, client, token):
        ws = stack.enter_context(client.websocket_connect("/ws"))
        ws.send_json(command("Authenticate", {"ticket": token}))
        hello = ws.receive_json()
        assert hello["type"] == "Authenticated"
        return ws, hello["payload"]["active_match_id"]

    def join(ws):
        ws.send_json(command("QueueJoin", {"mode": "MOBA"}))
        assert ws.receive_json()["payload"]["code"] == "QUEUED"

    app = factory()
    with TestClient(app) as client, ExitStack() as stack:
        public, _ = authenticate(stack, client, signed(outsider))
        join(public)
        a, _ = authenticate(stack, client, signed(alice, bob))
        join(a)
        assert not app.state.runtime.rooms
        b, _ = authenticate(stack, client, signed(bob, alice))
        join(b)
        found = a.receive_json()
        assert found["type"] == "MatchFound"
        match_id = found["match_id"]
        assert b.receive_json()["match_id"] == match_id
        room = app.state.runtime.rooms[match_id]
        assert {room.white, room.black} == {str(alice.player_id), str(bob.player_id)}
        other, _ = authenticate(stack, client, signed(opponent))
        join(other)
        public_room = public.receive_json()["match_id"]
        assert other.receive_json()["match_id"] == public_room != match_id

        # A ticket for a different invited pair cannot replace Alice's active game.
        with client.websocket_connect("/ws") as wrong:
            wrong.send_json(command("Authenticate", {"ticket": signed(alice, outsider, uuid4())}))
            with pytest.raises(WebSocketDisconnect) as error:
                wrong.receive_json()
            assert error.value.code == 4409

        # A player whose friend never joins leaves the waiting screen at the signed deadline.
        waiting = AuthIdentity(uuid4(), "waiting", uuid4())
        expiring = issuer.issue(
            waiting,
            invite_id=uuid4(),
            peer_id=uuid4(),
            join_until=datetime.now(UTC) + timedelta(seconds=2),
        )
        lone, _ = authenticate(stack, client, expiring.ticket)
        join(lone)
        with pytest.raises(WebSocketDisconnect) as error:
            lone.receive_json()
        assert error.value.code == 4408

    restored = factory()
    with TestClient(restored) as client, ExitStack() as stack:
        a, active = authenticate(stack, client, signed(alice))
        assert active == match_id
        b, active = authenticate(stack, client, signed(bob, alice))
        assert active == match_id
        a.send_json(command("ResumeMatch", match_id=match_id))
        assert a.receive_json()["payload"]["code"] == "RESUMED"
        version = restored.state.runtime.rooms[match_id].version
        finish = command("Resign", match_id=match_id, expected_version=version)
        a.send_json(finish)
        while True:
            event = a.receive_json()
            if event.get("request_id") == finish["request_id"]:
                assert event["payload"]["accepted"]
                break
        # A fresh queue command on the same connection also cannot start another match.
        search = command("QueueJoin", {"mode": "MOBA"})
        b.send_json(search)
        while True:
            event = b.receive_json()
            if event.get("request_id") == search["request_id"]:
                assert event["payload"]["code"] == "INVITATION_UNAVAILABLE"
                break

    with TestClient(factory()) as client, client.websocket_connect("/ws") as replay:
        replay.send_json(command("Authenticate", {"ticket": signed(alice, bob)}))
        with pytest.raises(WebSocketDisconnect) as error:
            replay.receive_json()
        assert error.value.code == 4409
