"""The JWT compatibility bridge binds its short internal handle to one connection."""

import asyncio
import json

import pytest

from cg_backend.game_access.admission import ConnectionTicketVerifier

JWT = "signed-admission." + "x" * 600
SCOPE = {"type": "websocket", "path": "/ws"}


async def test_sandbox_bridge_only_substitutes_its_own_route():
    signed = SignedVerifier()
    admission = ConnectionTicketVerifier(signed, max_message_bytes=16384)

    async def receive():
        return authenticate(JWT)

    async def app(scope, receive, send):
        event = await receive()
        token = json.loads(event["text"])["payload"]["ticket"]
        if scope["path"] == "/ws/sandbox":
            assert token != JWT
            assert admission.verify(token) == "verified-player"
        else:
            assert token == JWT

    secured = admission.wrap(app, websocket_path="/ws/sandbox")
    await secured({**SCOPE, "path": "/ws/sandbox"}, receive, no_send)
    await secured(SCOPE, receive, no_send)
    assert signed.calls == [JWT]


class SignedVerifier:
    def __init__(self):
        self.calls = []

    def verify(self, ticket):
        self.calls.append(ticket)
        return "verified-player" if ticket == JWT else None


def authenticate(ticket):
    return {
        "type": "websocket.receive",
        "text": json.dumps(
            {
                "type": "Authenticate",
                "payload": {"ticket": ticket},
            }
        ),
    }


async def no_send(_event):
    pass


async def test_long_jwt_becomes_one_use_handle_across_receive_child_task():
    signed = SignedVerifier()
    admission = ConnectionTicketVerifier(signed, max_message_bytes=16384)
    events = iter([{"type": "websocket.connect"}, authenticate(JWT)])
    handles = []

    async def receive():
        return next(events)

    async def app(scope, receive, send):
        assert await receive() == {"type": "websocket.connect"}
        # This matches the unchanged server's wait_for(receive(...)) task boundary.
        event = await asyncio.wait_for(receive(), 1)
        handle = json.loads(event["text"])["payload"]["ticket"]
        assert len(JWT) > 256 and len(handle) == 43
        assert handle != JWT and JWT not in event["text"]
        handles.append(handle)
        assert admission.verify("\u00e9") is None
        assert admission.verify(JWT) is None
        assert admission.verify(handle) == "verified-player"
        assert admission.verify(handle) is None

    await admission.wrap(app)(SCOPE, receive, no_send)
    assert signed.calls == [JWT]
    assert admission.verify(handles[0]) is None


async def test_concurrent_connections_cannot_consume_each_others_handle():
    admission = ConnectionTicketVerifier(SignedVerifier(), max_message_bytes=16384)
    handles, results = {}, {}
    both_received = asyncio.Event()

    async def app(scope, receive, send):
        event = await asyncio.wait_for(receive(), 1)
        name = scope["connection"]
        handle = json.loads(event["text"])["payload"]["ticket"]
        handles[name] = handle
        if len(handles) == 2:
            both_received.set()
        await asyncio.wait_for(both_received.wait(), 1)
        other = handles["bob" if name == "alice" else "alice"]
        assert admission.verify(other) is None
        results[name] = admission.verify(handle)

    async def receive():
        return authenticate(JWT)

    wrapped = admission.wrap(app)
    await asyncio.gather(
        *(wrapped({**SCOPE, "connection": name}, receive, no_send) for name in ("alice", "bob"))
    )
    assert handles["alice"] != handles["bob"]
    assert results == {"alice": "verified-player", "bob": "verified-player"}


@pytest.mark.parametrize(
    "event",
    [
        authenticate("alice-local"),
        {"type": "websocket.receive", "text": "not JSON"},
        {"type": "websocket.receive", "text": "[]"},
        {"type": "websocket.receive", "text": "x" * 16385},
        {"type": "websocket.receive", "bytes": b"binary"},
        {"type": "websocket.receive", "text": '{"type":"QueueJoin","payload":{}}'},
    ],
)
async def test_invalid_or_non_authentication_frames_stay_under_server_validation(event):
    admission = ConnectionTicketVerifier(SignedVerifier(), max_message_bytes=16384)

    async def receive():
        return event

    async def app(scope, receive, send):
        assert await receive() == event
        assert admission.verify("alice-local") is None
        # A later frame may never establish initial admission.
        assert await receive() == event

    await admission.wrap(app)(SCOPE, receive, no_send)


async def test_only_first_data_frame_can_provide_admission():
    admission = ConnectionTicketVerifier(SignedVerifier(), max_message_bytes=16384)
    first = {"type": "websocket.receive", "text": "{}"}
    second = authenticate(JWT)
    events = iter([first, second])

    async def receive():
        return next(events)

    async def app(scope, receive, send):
        assert await receive() == first
        assert await receive() == second

    await admission.wrap(app)(SCOPE, receive, no_send)
