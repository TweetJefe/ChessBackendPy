"""Bridge JWT admission to the unchanged server's 256-character ticket field.

The external client sends its signed JWT. Before the first Authenticate frame
reaches the server, this ASGI adapter verifies it offline and substitutes a
random connection-bound handle. The injected synchronous verifier consumes that
handle exactly once. No process-wide ticket registry or server monkeypatch is
needed, and a handle from another connection has no authority.
"""

from __future__ import annotations

import hmac
import json
import secrets
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from cg_backend.game_access.tickets.verifier import GameTicketVerifier


@dataclass(slots=True)
class _AdmissionState:
    handle: str | None = field(default=None, repr=False)
    principal: Any | None = None


class ConnectionTicketVerifier:
    def __init__(self, verifier: GameTicketVerifier, *, max_message_bytes: int) -> None:
        self._verifier = verifier
        self._max_message_bytes = max_message_bytes
        self._state: ContextVar[_AdmissionState | None] = ContextVar("game_admission", default=None)

    def verify(self, ticket: str) -> Any | None:
        state = self._state.get()
        if (
            state is None
            or state.handle is None
            or not isinstance(ticket, str)
            or not ticket.isascii()
            or not hmac.compare_digest(ticket, state.handle)
        ):
            return None
        principal = state.principal
        state.handle = state.principal = None
        return principal

    def wrap(
        self, app: Any, *, websocket_app: Any | None = None, websocket_path: str = "/ws"
    ) -> Any:
        if websocket_path not in {"/ws", "/ws/sandbox"}:
            raise ValueError("Unsupported admission WebSocket path")
        return _AdmissionApp(app, self, websocket_app, websocket_path)


class _AdmissionApp:
    def __init__(
        self,
        app: Any,
        admission: ConnectionTicketVerifier,
        websocket_app: Any,
        websocket_path: str,
    ) -> None:
        self._app, self._admission = app, admission
        self._websocket_app = websocket_app if websocket_app is not None else app
        self._websocket_path = websocket_path

    def __getattr__(self, name: str) -> Any:
        return getattr(self._app, name)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "websocket" or scope.get("path") != self._websocket_path:
            await self._app(scope, receive, send)
            return
        admission = self._admission
        # A mutable state object is shared with wait_for's receive child task;
        # changing a ContextVar only inside that task would not reach verify().
        state = _AdmissionState()
        context_token = admission._state.set(state)
        first_frame = True

        async def receive_with_admission():
            nonlocal first_frame
            event = await receive()
            if event["type"] != "websocket.receive" or not first_frame:
                return event
            first_frame = False
            raw = event.get("text")
            if (
                not isinstance(raw, str)
                or len(raw) > admission._max_message_bytes
                or len(raw.encode("utf-8")) > admission._max_message_bytes
            ):
                return event
            try:
                envelope = json.loads(raw)
                if not isinstance(envelope, dict) or envelope.get("type") != "Authenticate":
                    return event
                payload = envelope.get("payload")
                if not isinstance(payload, dict) or not isinstance(payload.get("ticket"), str):
                    return event
                principal = admission._verifier.verify(payload["ticket"])
                if principal is None:
                    return event
                state.handle = secrets.token_urlsafe(32)
                state.principal = principal
                payload["ticket"] = state.handle
                return {**event, "text": json.dumps(envelope, separators=(",", ":"))}
            except (ValueError, TypeError, RecursionError):
                # The original server owns protocol errors and close codes.
                return event

        try:
            await self._websocket_app(scope, receive_with_admission, send)
        finally:
            state.handle = state.principal = None
            admission._state.reset(context_token)
