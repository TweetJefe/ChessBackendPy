from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


def create_engine(database_url: str) -> AsyncEngine:
    if not database_url.startswith("postgresql+asyncpg://"):
        raise ValueError("DATABASE_URL must use postgresql+asyncpg://")
    return create_async_engine(
        database_url,
        pool_pre_ping=True,
        isolation_level="READ COMMITTED",
    )
