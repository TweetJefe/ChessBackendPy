from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.auth.domain import AuthIdentity, InvalidToken
from cg_backend.auth.orm import AuthCredential, AuthSession
from cg_backend.auth.sessions.store import is_active
from cg_backend.auth.sessions.tokens import AccessTokens


class SessionAuthenticator:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], tokens: AccessTokens) -> None:
        self.sessions = sessions
        self.tokens = tokens

    async def authenticate(self, access_token: str) -> AuthIdentity:
        claims = self.tokens.decode(access_token)
        async with self.sessions() as session:
            row = (
                await session.execute(
                    select(AuthSession, AuthCredential)
                    .join(AuthCredential, AuthCredential.player_id == AuthSession.player_id)
                    .where(
                        AuthSession.session_id == claims.session_id,
                        AuthSession.player_id == claims.player_id,
                    )
                )
            ).first()
            if row is None or not is_active(row[0], datetime.now(UTC)):
                raise InvalidToken("Session is expired or revoked")
            return AuthIdentity(
                row[1].player_id,
                row[1].username,
                row[0].session_id,
                auth_method="playtest" if row[1].password_hash is None else "password",
                session_expires_at=row[0].expires_at,
            )
