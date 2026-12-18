import asyncio

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

CHECK_TIMEOUT_SECONDS = 2.0


async def _check_db(session: AsyncSession) -> bool:
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            await session.execute(text("SELECT 1"))
    except Exception:
        return False
    return True


async def _check_redis(redis: Redis) -> bool:
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            await redis.ping()
    except Exception:
        return False
    return True


async def failing_dependencies(session: AsyncSession, redis: Redis) -> list[str]:
    """Names of the dependencies that do not answer. Empty means ready."""
    failing: list[str] = []
    if not await _check_db(session):
        failing.append("database")
    if not await _check_redis(redis):
        failing.append("redis")
    return failing
