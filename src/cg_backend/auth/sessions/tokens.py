"""Issue and verify access JWTs and generate opaque refresh tokens."""

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import jwt

from cg_backend.auth.domain import InvalidToken


@dataclass(frozen=True, slots=True)
class AccessClaims:
    player_id: UUID
    session_id: UUID
    issued_at: datetime
    expires_at: datetime


class AccessTokens:
    def __init__(
        self,
        secret: str,
        *,
        issuer: str = "cg-backend",
        audience: str = "cg-api",
        ttl_seconds: int = 900,
    ) -> None:
        if not isinstance(secret, str) or len(secret.encode("utf-8")) < 32:
            raise ValueError("JWT secret must contain at least 32 bytes")
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600:
            raise ValueError("Access token lifetime must be between 1 and 3600 seconds")
        if not issuer or not audience:
            raise ValueError("JWT issuer and audience must not be empty")
        self._secret = secret
        self._issuer = issuer
        self._audience = audience
        self.ttl_seconds = ttl_seconds

    def issue(
        self,
        player_id: UUID,
        session_id: UUID,
        now: datetime,
        *,
        expires_at: datetime | None = None,
    ) -> str:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Access token timestamps must be timezone aware")
        issued_at = int(now.timestamp())
        expiry = issued_at + self.ttl_seconds
        if expires_at is not None:
            expiry = min(expiry, int(expires_at.timestamp()))
        if expiry <= issued_at:
            raise InvalidToken("Session period ended")
        return jwt.encode(
            {
                "sub": str(player_id),
                "sid": str(session_id),
                "jti": str(uuid4()),
                "iss": self._issuer,
                "aud": self._audience,
                "iat": issued_at,
                "nbf": issued_at,
                "exp": expiry,
                "token_use": "access",
            },
            self._secret,
            algorithm="HS256",
        )

    def decode(self, token: str) -> AccessClaims:
        if not isinstance(token, str) or not token or len(token) > 8192:
            raise InvalidToken("Invalid access token")
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=["HS256"],
                issuer=self._issuer,
                audience=self._audience,
                options={
                    "require": [
                        "sub",
                        "sid",
                        "jti",
                        "iss",
                        "aud",
                        "iat",
                        "nbf",
                        "exp",
                        "token_use",
                    ],
                    "strict_aud": True,
                },
            )
            if claims["token_use"] != "access":
                raise ValueError("Wrong token purpose")
            issued_at, not_before, expires_at = (claims[key] for key in ("iat", "nbf", "exp"))
            if any(type(value) is not int for value in (issued_at, not_before, expires_at)):
                raise ValueError("NumericDate claims must be integers")
            if (
                issued_at < 0
                or not_before != issued_at
                or not (0 < expires_at - issued_at <= self.ttl_seconds)
            ):
                raise ValueError("Invalid access token lifetime")
            for key in ("sub", "sid", "jti"):
                if not isinstance(claims[key], str):
                    raise ValueError("Invalid token identifier")
            player_id, session_id = UUID(claims["sub"]), UUID(claims["sid"])
            UUID(claims["jti"])
            return AccessClaims(
                player_id=player_id,
                session_id=session_id,
                issued_at=datetime.fromtimestamp(issued_at, UTC),
                expires_at=datetime.fromtimestamp(expires_at, UTC),
            )
        except (jwt.PyJWTError, ValueError, TypeError, OverflowError, OSError) as exc:
            raise InvalidToken("Invalid access token") from exc


def random_refresh_token() -> str:
    return secrets.token_urlsafe(32)


def refresh_digest(token: str) -> str:
    if not isinstance(token, str) or re.fullmatch(r"[A-Za-z0-9_-]{43}", token) is None:
        raise InvalidToken("Invalid refresh token")
    return hashlib.sha256(token.encode("ascii")).hexdigest()
