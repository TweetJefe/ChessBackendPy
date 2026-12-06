from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import async_sessionmaker

from cg_backend.database.engine import create_engine
from cg_backend.players.models import Player


async def bootstrap_player(player_id: UUID, database_url: str) -> None:
    engine = create_engine(database_url)
    try:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions.begin() as session:
            await session.execute(
                insert(Player).values(player_id=player_id).on_conflict_do_nothing()
            )
    finally:
        await engine.dispose()
