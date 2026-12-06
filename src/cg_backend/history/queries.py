from typing import Any
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.matches.models import Match, MatchPlayer


def _matches_for(player_id: UUID) -> Select[tuple[dict[str, Any]]]:
    return (
        select(Match.payload)
        .join(MatchPlayer, MatchPlayer.match_id == Match.match_id)
        .where(MatchPlayer.player_id == player_id)
    )


class MatchHistory:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]):
        self._sessions = sessions

    async def history(self, player_id: UUID, limit: int = 20, offset: int = 0) -> list[dict]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid pagination")
        query = (
            _matches_for(player_id)
            .order_by(Match.finished_at.desc(), Match.match_id.desc())
            .limit(limit)
            .offset(offset)
        )
        async with self._sessions() as session:
            return list(await session.scalars(query))

    async def details(self, player_id: UUID, match_id: UUID) -> dict | None:
        async with self._sessions() as session:
            return await session.scalar(_matches_for(player_id).where(Match.match_id == match_id))
