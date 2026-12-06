from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .models import PlayerStats


class PlayerStatistics:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]):
        self._sessions = sessions

    async def stats(self, player_id: UUID) -> dict[str, Any]:
        async with self._sessions() as session:
            row = await session.get(PlayerStats, player_id)
            counts = {
                field: getattr(row, field) if row else 0
                for field in ("matches", "wins", "losses", "draws")
            }
            return {
                "player_id": str(player_id),
                **counts,
                "win_rate": counts["wins"] / counts["matches"] if counts["matches"] else 0.0,
            }
