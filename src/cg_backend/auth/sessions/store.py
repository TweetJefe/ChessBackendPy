"""Session lookups and revocation inside an existing database transaction."""

from datetime import UTC, datetime
from typing import TypeGuard
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cg_backend.auth.domain import AuthIdentity, InvalidToken
from cg_backend.auth.orm import AuthSession, RefreshToken


def is_active(login: AuthSession | None, now: datetime) -> TypeGuard[AuthSession]:
    return login is not None and login.revoked_at is None and login.expires_at > now


async def require_active_identity(
    session: AsyncSession, identity: AuthIdentity, *, lock: bool = False
) -> None:
    login = await session.get(AuthSession, identity.session_id, with_for_update=lock)
    if not is_active(login, datetime.now(UTC)) or login.player_id != identity.player_id:
        raise InvalidToken("Session is expired or revoked")


async def lock_session_for_refresh(session: AsyncSession, digest: str) -> AuthSession | None:
    session_id = await session.scalar(
        select(RefreshToken.session_id).where(RefreshToken.token_hash == digest)
    )
    if session_id is None:
        return None
    # Refresh, token reuse and logout must serialize on the same session row.
    return await session.scalar(
        select(AuthSession).where(AuthSession.session_id == session_id).with_for_update()
    )


async def revoke_account_sessions(
    session: AsyncSession,
    player_id: UUID,
    reason: str,
    requesting_session: UUID | None = None,
) -> None:
    # Caller holds the credential lock, so a concurrent login cannot be missed.
    rows = (
        await session.scalars(
            select(AuthSession)
            .where(AuthSession.player_id == player_id)
            .order_by(AuthSession.session_id)
            .with_for_update()
        )
    ).all()
    now = datetime.now(UTC)
    if requesting_session is not None:
        current = next((row for row in rows if row.session_id == requesting_session), None)
        if not is_active(current, now):
            raise InvalidToken("Session is expired or revoked")
    for row in rows:
        if row.revoked_at is None:
            row.revoked_at = now
            row.revocation_reason = reason
