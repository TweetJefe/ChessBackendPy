"""PostgreSQL tests use isolated schemas and the real Alembic migration."""

import os
import re
from uuid import uuid4

import pytest
from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import (
    async_sessionmaker,
    create_async_engine,
)

from cg_backend.history.queries import MatchHistory
from cg_backend.matches.recording import MatchResultRecorder
from cg_backend.players.models import Player
from cg_backend.statistics.queries import PlayerStatistics
from tests.support.database import OUTSIDER, PLAYER_A, PLAYER_B, Database


@pytest.fixture
async def database():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration tests")
    if not url.startswith("postgresql+asyncpg://"):
        pytest.fail("TEST_DATABASE_URL must use postgresql+asyncpg://")
    schema = f"test_{uuid4().hex}"
    # Only this newly generated schema is ever removed; public is never modified.
    assert re.fullmatch(r"test_[a-f0-9]{32}", schema)
    admin = create_async_engine(url, isolation_level="READ COMMITTED")
    engine = create_async_engine(
        url,
        isolation_level="READ COMMITTED",
        connect_args={"server_settings": {"search_path": schema}},
    )
    created = False
    try:
        async with admin.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        created = True

        sessions = async_sessionmaker(engine, expire_on_commit=False)
        database = Database(
            engine,
            sessions,
            MatchResultRecorder(sessions),
            MatchHistory(sessions),
            PlayerStatistics(sessions),
        )
        await database.migrate("head")
        async with sessions() as session, session.begin():
            await session.execute(
                insert(Player),
                [{"player_id": player_id} for player_id in (PLAYER_A, PLAYER_B, OUTSIDER)],
            )
        yield database
    finally:
        await engine.dispose()
        if created:
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()
