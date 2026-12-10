import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

EXPECTED_REVISION = "0007_playtest_profiles"


class DatabaseReadiness:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def __call__(self) -> bool:
        async with asyncio.timeout(3), self.engine.connect() as connection:
            revisions = await connection.scalars(text("SELECT version_num FROM alembic_version"))
            return set(revisions) == {EXPECTED_REVISION}
