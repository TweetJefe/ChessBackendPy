"""Issue initial and rotated token pairs in the caller's transaction."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from cg_backend.auth.domain import TokenPair
from cg_backend.auth.orm import AuthCredential, AuthSession, RefreshToken
from cg_backend.auth.sessions.tokens import AccessTokens, random_refresh_token, refresh_digest


class SessionIssuer:
    def __init__(self, tokens: AccessTokens, refresh_ttl_seconds: int) -> None:
        if type(refresh_ttl_seconds) is not int or refresh_ttl_seconds <= tokens.ttl_seconds:
            raise ValueError("Refresh lifetime must exceed access lifetime")
        self.tokens = tokens
        self.refresh_ttl_seconds = refresh_ttl_seconds

    async def issue(
        self, session: AsyncSession, credential: AuthCredential, device_name: str | None
    ) -> TokenPair:
        now = datetime.now(UTC)
        login = AuthSession(
            session_id=uuid4(),
            player_id=credential.player_id,
            device_name=device_name,
            created_at=now,
            last_used_at=now,
            expires_at=now + timedelta(seconds=self.refresh_ttl_seconds),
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
            access_token=self.tokens.issue(credential.player_id, login.session_id, now),
            refresh_token=raw_refresh,
            expires_in=self.tokens.ttl_seconds,
            refresh_expires_at=login.expires_at,
            session_id=login.session_id,
            player_id=credential.player_id,
            username=credential.username,
        )
