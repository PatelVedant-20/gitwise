from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings


@asynccontextmanager
async def task_session() -> AsyncIterator[AsyncSession]:
    """One session for one task run.

    Each run uses `asyncio.run`, so each gets its own event loop. A pooled engine would
    hand a connection made on an older loop to the next one and fail, hence NullPool and
    a fresh engine per run. Never share this session across concurrent tasks.
    """
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            yield session
    finally:
        await engine.dispose()
