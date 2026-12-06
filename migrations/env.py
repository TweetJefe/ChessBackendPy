import asyncio

from alembic import context

from cg_backend.config import env_secret
from cg_backend.database.engine import create_engine
from cg_backend.database.metadata import metadata

config = context.config
target_metadata = metadata


def run(connection):
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def online():
    engine = create_engine(database_url())
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run)
    finally:
        await engine.dispose()


def database_url():
    value = env_secret("DATABASE_URL")
    if not value:
        raise ValueError("DATABASE_URL or DATABASE_URL_FILE is required")
    return value


if context.is_offline_mode():
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()
elif config.attributes.get("connection") is not None:
    run(config.attributes["connection"])
else:
    asyncio.run(online())
