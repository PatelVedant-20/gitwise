import os
from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Read directly until the settings module arrives in Phase 4.
DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+asyncpg://gitwise:gitwise@localhost:5433/gitwise"
)

engine = create_async_engine(DATABASE_URL, pool_size=5, max_overflow=5, pool_pre_ping=True)
async_session_factory = async_sessionmaker(engine, expire_on_commit=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    # One session per request. An AsyncSession is not safe for concurrent use,
    # so never share it across concurrent tasks.
    async with async_session_factory() as session:
        yield session
