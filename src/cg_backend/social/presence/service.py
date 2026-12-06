from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.auth.domain import AuthIdentity, InvalidInput
from cg_backend.auth.orm import AuthSession
from cg_backend.social.presence.models import Presence

PRESENCE_TTL = timedelta(seconds=65)


class PresenceService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        clock: Callable[[], datetime] | None = None,
    ):
        self.sessions = sessions
        self.now = clock or (lambda: datetime.now(UTC))

    async def heartbeat(self, identity: AuthIdentity, status: str) -> None:
        if status not in {"online", "away"}:
            raise InvalidInput("Invalid presence")
        async with self.sessions() as db, db.begin():
            statement = insert(Presence).values(
                session_id=identity.session_id, status=status, seen_at=self.now()
            )
            await db.execute(
                statement.on_conflict_do_update(
                    index_elements=[Presence.session_id],
                    set_={
                        "status": statement.excluded.status,
                        "seen_at": statement.excluded.seen_at,
                    },
                )
            )


async def active_statuses(
    db: AsyncSession, player_ids: list[UUID], now: datetime
) -> dict[UUID, str]:
    """Aggregate unexpired session heartbeats for the requested players."""
    if not player_ids:
        return {}
    rows = await db.execute(
        select(AuthSession.player_id, func.bool_or(Presence.status == "online"))
        .join(Presence, Presence.session_id == AuthSession.session_id)
        .where(
            AuthSession.player_id.in_(player_ids),
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
            Presence.seen_at > now - PRESENCE_TTL,
        )
        .group_by(AuthSession.player_id)
    )
    return {player_id: "online" if online else "away" for player_id, online in rows}
