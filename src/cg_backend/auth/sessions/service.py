"""Inspect and revoke device sessions."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.auth.domain import AuthIdentity, InvalidToken, SessionInfo, SessionNotFound
from cg_backend.auth.orm import AuthCredential, AuthSession
from cg_backend.auth.sessions.store import (
    lock_session_for_refresh,
    require_active_identity,
    revoke_account_sessions,
)
from cg_backend.auth.sessions.tokens import refresh_digest


class SessionService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    async def logout(self, refresh_token: str) -> None:
        try:
            digest = refresh_digest(refresh_token)
        except InvalidToken:
            return
        async with self.sessions() as session, session.begin():
            login = await lock_session_for_refresh(session, digest)
            if login is not None and login.revoked_at is None:
                login.revoked_at = datetime.now(UTC)
                login.revocation_reason = "LOGOUT"

    async def list_sessions(self, identity: AuthIdentity) -> list[SessionInfo]:
        async with self.sessions() as session:
            await require_active_identity(session, identity)
            rows = (
                await session.scalars(
                    select(AuthSession)
                    .where(
                        AuthSession.player_id == identity.player_id,
                        AuthSession.revoked_at.is_(None),
                        AuthSession.expires_at > datetime.now(UTC),
                    )
                    .order_by(AuthSession.created_at.desc(), AuthSession.session_id)
                )
            ).all()
            return [
                SessionInfo(
                    session_id=row.session_id,
                    created_at=row.created_at,
                    last_used_at=row.last_used_at,
                    expires_at=row.expires_at,
                    current=row.session_id == identity.session_id,
                    device_name=row.device_name,
                )
                for row in rows
            ]

    async def revoke_session(self, identity: AuthIdentity, session_id: UUID) -> None:
        async with self.sessions() as session, session.begin():
            await require_active_identity(session, identity)
            target = await session.scalar(
                select(AuthSession)
                .where(
                    AuthSession.session_id == session_id,
                    AuthSession.player_id == identity.player_id,
                )
                .with_for_update()
            )
            if target is None:
                raise SessionNotFound("Session not found")
            if target.revoked_at is None:
                target.revoked_at = datetime.now(UTC)
                target.revocation_reason = "USER_REVOKED"

    async def logout_all(self, identity: AuthIdentity) -> None:
        async with self.sessions() as session, session.begin():
            credential = await session.scalar(
                select(AuthCredential)
                .where(AuthCredential.player_id == identity.player_id)
                .with_for_update()
            )
            if credential is None:
                raise InvalidToken("Invalid session")
            await revoke_account_sessions(
                session, identity.player_id, "LOGOUT_ALL", requesting_session=identity.session_id
            )
