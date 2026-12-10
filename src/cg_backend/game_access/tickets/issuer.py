"""Issue signed Ed25519 game tickets after the backend authenticates a session."""

import time
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cg_backend.auth.domain import AuthIdentity, InvalidToken
from cg_backend.game_access.targets import validate_server_url

from .models import ISSUER, MAX_TICKET_SECONDS, PURPOSE, GameTicket, validate_audience


class GameTicketService:
    def __init__(
        self,
        private_pem: bytes,
        *,
        audience: str,
        server_url: str,
        ttl_seconds: int = 45,
        allow_insecure_local: bool = False,
        clock: Callable[[], float] = time.time,
    ) -> None:
        private_key = serialization.load_pem_private_key(private_pem, password=None)
        if not isinstance(private_key, Ed25519PrivateKey):
            raise ValueError("Game tickets require an Ed25519 private key")
        validate_audience(audience)
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= MAX_TICKET_SECONDS:
            raise ValueError("Game ticket lifetime must be between 1 and 120 seconds")
        self._private_key = private_key
        self._audience = audience
        self._server_url = validate_server_url(
            server_url, allow_insecure_local=allow_insecure_local
        )
        self._ttl_seconds = ttl_seconds
        self._clock = clock

    def issue(
        self,
        identity: AuthIdentity,
        *,
        invite_id: UUID | None = None,
        peer_id: UUID | None = None,
        join_until: datetime | None = None,
        mode: str = "MOBA",
    ) -> GameTicket:
        if mode not in {"MOBA", "SANDBOX"}:
            raise ValueError("Unsupported game admission mode")
        if mode == "SANDBOX" and any(
            value is not None for value in (invite_id, peer_id, join_until)
        ):
            raise ValueError("Sandbox admission cannot contain a match invitation")
        now = int(self._clock())
        expires = now + self._ttl_seconds
        if identity.session_expires_at is not None:
            expires = min(expires, int(identity.session_expires_at.timestamp()))
        if expires <= now:
            raise InvalidToken("Session period ended")
        invitation = {}
        if invite_id is not None:
            if peer_id is None or peer_id == identity.player_id or join_until is None:
                raise ValueError("Invalid invitation")
            invitation = {
                "invite_id": str(invite_id),
                "peer_id": str(peer_id),
                "join_until": int(join_until.timestamp()),
            }
        token = jwt.encode(
            {
                "iss": ISSUER,
                "aud": self._audience,
                "purpose": PURPOSE,
                "mode": mode,
                "sub": str(identity.player_id),
                "username": identity.username,
                "sid": str(identity.session_id),
                "jti": str(uuid4()),
                "iat": now,
                "nbf": now,
                "exp": expires,
                **invitation,
            },
            self._private_key,
            algorithm="EdDSA",
        )
        return GameTicket(
            token,
            datetime.fromtimestamp(expires, UTC),
            self._server_url + ("/sandbox" if mode == "SANDBOX" else ""),
            identity.player_id,
        )
