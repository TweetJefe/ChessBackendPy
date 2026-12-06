from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from cg_backend.history.queries import MatchHistory
from cg_backend.matches.models import DraftAction, DraftPlacement, Match, MatchPlayer
from cg_backend.matches.recording import MatchResultRecorder
from cg_backend.statistics.models import PlayerStats
from cg_backend.statistics.queries import PlayerStatistics

PLAYER_A = UUID("11111111-1111-4111-8111-111111111111")
PLAYER_B = UUID("22222222-2222-4222-8222-222222222222")
OUTSIDER = UUID("33333333-3333-4333-8333-333333333333")


@dataclass
class Database:
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]
    recorder: MatchResultRecorder
    history: MatchHistory
    statistics: PlayerStatistics

    async def migrate(self, revision: str, *, downgrade: bool = False) -> None:
        """Run the real migration chain against this test's isolated schema."""

        def migrate(connection):
            cfg = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
            cfg.attributes["connection"] = connection
            action = command.downgrade if downgrade else command.upgrade
            action(cfg, revision)

        async with self.engine.begin() as connection:
            await connection.run_sync(migrate)


async def row_counts(database):
    async with database.sessions() as session:
        return {
            table.__tablename__: await session.scalar(select(func.count()).select_from(table))
            for table in (Match, MatchPlayer, DraftAction, DraftPlacement, PlayerStats)
        }
