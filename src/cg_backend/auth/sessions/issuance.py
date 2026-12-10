"""Issue initial and rotated token pairs in the caller's transaction."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from cg_backend.auth.domain import InvalidToken, TokenPair
from cg_backend.auth.orm import AuthCredential, AuthSession, RefreshToken
from cg_backend.auth.sessions.tokens import AccessTokens, random_refresh_token, refresh_digest


class SessionIssuer:
    def __init__(self, tokens: AccessTokens, refresh_ttl_seconds: int) -> None:
        if type(refresh_ttl_seconds) is not int or refresh_ttl_seconds <= tokens.ttl_seconds:
            raise ValueError("Refresh lifetime must exceed access lifetime")
        self.tokens = tokens
        self.refresh_ttl_seconds = refresh_ttl_seconds

    async def issue(
        self,
        session: AsyncSession,
        credential: AuthCredential,
        device_name: str | None,
        *,
        expires_at: datetime | None = None,
    ) -> TokenPair:
        now = datetime.now(UTC)
        expiry = now + timedelta(seconds=self.refresh_ttl_seconds)
        if expires_at is not None:
            expiry = min(expiry, expires_at)
        if expiry <= now:
            raise InvalidToken("Session period ended")
        login = AuthSession(
            session_id=uuid4(),
            player_id=credential.player_id,
            device_name=device_name,
            created_at=now,
            last_used_at=now,
            expires_at=expiry,
        )
        session.add(login)
        await session.flush()
        return self.issue_token_pair(session, credential, login, now)

    def issue_token_pair(
        self, session: AsyncSession, credential: AuthCredential, login: AuthSession, now: datetime
    ) -> TokenPair:
        raw_refresh = random_refresh_token()
        session.add(
            RefreshToken(
                token_hash=refresh_digest(raw_refresh),
                session_id=login.session_id,
                created_at=now,
                expires_at=login.expires_at,
            )
        )
        return TokenPair(
            access_token=self.tokens.issue(
                credential.player_id, login.session_id, now, expires_at=login.expires_at
            ),
            refresh_token=raw_refresh,
            expires_in=min(
                self.tokens.ttl_seconds, int(login.expires_at.timestamp()) - int(now.timestamp())
            ),
            refresh_expires_at=login.expires_at,
            session_id=login.session_id,
            player_id=credential.player_id,
            username=credential.username,
            auth_method="playtest" if credential.password_hash is None else "password",
        )
