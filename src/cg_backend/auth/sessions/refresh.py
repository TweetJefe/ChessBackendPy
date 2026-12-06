from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.auth.domain import InvalidToken, TokenPair
from cg_backend.auth.orm import AuthCredential, RefreshToken
from cg_backend.auth.sessions.issuance import SessionIssuer
from cg_backend.auth.sessions.store import is_active, lock_session_for_refresh
from cg_backend.auth.sessions.tokens import refresh_digest


class RefreshTokenService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], issuer: SessionIssuer) -> None:
        self.sessions = sessions
        self.issuer = issuer

    async def refresh(self, refresh_token: str) -> TokenPair:
        digest = refresh_digest(refresh_token)
        async with self.sessions() as session, session.begin():
            login = await lock_session_for_refresh(session, digest)
            now = datetime.now(UTC)
            if not is_active(login, now):
                raise InvalidToken("Invalid refresh token")
            token = await session.get(RefreshToken, digest, populate_existing=True)
            if token is None or token.expires_at <= now:
                raise InvalidToken("Invalid refresh token")
            if token.consumed_at is not None:
                login.revoked_at = now
                login.revocation_reason = "REFRESH_REUSE"
            else:
                credential = await session.get(AuthCredential, login.player_id)
                if credential is None:
                    raise InvalidToken("Invalid refresh token")
                token.consumed_at = now
                login.last_used_at = now
                return self.issuer.issue_token_pair(session, credential, login, now)
        # Commit reuse revocation before rejecting the token.
        raise InvalidToken("Invalid refresh token")
