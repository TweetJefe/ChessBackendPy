"""Verify game tickets offline with the public key for the configured audience."""

import re
import time
from collections.abc import Callable
from typing import Any
from uuid import UUID

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .models import (
    ISSUER,
    MAX_TICKET_SECONDS,
    PURPOSE,
    InvitedPlayer,
    NamedPlayer,
    validate_audience,
)


class GameTicketVerifier:
    """Synchronous implementation of the server's TicketVerifier protocol.

    Only the public key enters this adapter. ``principal_factory`` lets tests
    verify admission without importing or installing the game server.
    """

    def __init__(
        self,
        public_pem: bytes,
        *,
        audience: str,
        max_ttl_seconds: int = MAX_TICKET_SECONDS,
        clock: Callable[[], float] = time.time,
        principal_factory: Callable[[str], Any] | None = None,
        mode: str = "MOBA",
    ) -> None:
        if mode not in {"MOBA", "SANDBOX"}:
            raise ValueError("Unsupported game admission mode")
        public_key = serialization.load_pem_public_key(public_pem)
        if not isinstance(public_key, Ed25519PublicKey):
            raise ValueError("Game tickets require an Ed25519 public key")
        validate_audience(audience)
        if type(max_ttl_seconds) is not int or not 1 <= max_ttl_seconds <= MAX_TICKET_SECONDS:
            raise ValueError("Game ticket maximum lifetime must be between 1 and 120 seconds")
        self._public_key = public_key
        self._audience = audience
        self._max_ttl_seconds = max_ttl_seconds
        self._clock = clock
        self._principal_factory = principal_factory
        self._mode = mode

    def verify(self, ticket: str) -> Any | None:
        if not isinstance(ticket, str) or not ticket or len(ticket) > 8192:
            return None
        try:
            claims = jwt.decode(
                ticket,
                self._public_key,
                algorithms=["EdDSA"],
                issuer=ISSUER,
                audience=self._audience,
                options={
                    "require": [
                        "iss",
                        "aud",
                        "purpose",
                        "mode",
                        "sub",
                        "sid",
                        "jti",
                        "iat",
                        "nbf",
                        "exp",
                    ],
                    "verify_iat": False,
                    "verify_nbf": False,
                    "verify_exp": False,
                    "strict_aud": True,
                },
            )
            if claims["purpose"] != PURPOSE or claims["mode"] != self._mode:
                return None
            username = claims.get("username")
            if username is not None and (
                not isinstance(username, str)
                or re.fullmatch(r"[A-Za-z0-9_]{3,32}", username) is None
            ):
                return None
            for name in ("sub", "sid", "jti"):
                value = claims[name]
                if not isinstance(value, str) or str(UUID(value)) != value:
                    return None
            if any(type(claims[name]) is not int for name in ("iat", "nbf", "exp")):
                return None
            now = self._clock()
            issued, not_before, expires = (claims[name] for name in ("iat", "nbf", "exp"))
            if not (
                issued >= 0
                and issued == not_before
                and issued <= now < expires
                and 0 < expires - issued <= self._max_ttl_seconds
            ):
                return None
            private = {"invite_id", "peer_id", "join_until"}
            if claims.keys() & private:
                if self._mode == "SANDBOX":
                    return None
                if not private <= claims.keys():
                    return None
                for key in ("invite_id", "peer_id"):
                    if not isinstance(claims[key], str) or str(UUID(claims[key])) != claims[key]:
                        return None
                if (
                    claims["peer_id"] == claims["sub"]
                    or type(claims["join_until"]) is not int
                    or now >= claims["join_until"]
                ):
                    return None
                return InvitedPlayer(
                    claims["sub"],
                    claims["invite_id"],
                    claims["peer_id"],
                    claims["join_until"],
                    username,
                )
        except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
            return None
        if self._principal_factory is not None:
            return self._principal_factory(claims["sub"])
        if username is not None:
            return NamedPlayer(claims["sub"], username)
        from mobachess_server.connection.admission import Principal

        return Principal(player_id=claims["sub"])
