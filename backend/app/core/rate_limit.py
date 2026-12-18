"""Redis-backed rate limits and daily quotas.

Both use fixed windows: INCR a counter and EXPIRE it. The expiry is set with NX in the
same transaction as the INCR, so a crash can never leave a counter without a TTL.
"""

import math
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis

from app.api.deps import CurrentUser, RedisDep
from app.core.errors import AppError


async def _hit(redis: Redis, key: str, ttl_seconds: int) -> tuple[int, int]:
    """Count one hit. Returns (hits in the window, seconds until the window resets)."""
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(key)
        pipe.expire(key, ttl_seconds, nx=True)
        pipe.ttl(key)
        count, _, ttl = await pipe.execute()
    return int(count), max(int(ttl), 1)


def rate_limit(name: str, limit: int, window_seconds: int) -> Callable[..., Awaitable[None]]:
    """Dependency factory: at most `limit` calls per user per `window_seconds`."""

    async def dependency(user: CurrentUser, redis: RedisDep) -> None:
        count, retry_after = await _hit(redis, f"rl:{name}:{user.id}", window_seconds)
        if count > limit:
            raise AppError(
                "rate_limited",
                f"Too many requests. Try again in {retry_after} seconds.",
                429,
                {"Retry-After": str(retry_after)},
            )

    return dependency


def seconds_until_utc_midnight(now: datetime) -> int:
    midnight = (now.astimezone(UTC) + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return max(math.ceil((midnight - now).total_seconds()), 1)


async def consume_import_quota(
    redis: Redis, user_id: int, limit: int, now: datetime | None = None
) -> None:
    """Spend one of the user's imports for today (UTC). Raises quota_exceeded when none are left."""
    now = now or datetime.now(UTC)
    key = f"quota:import:{user_id}:{now.strftime('%Y%m%d')}"
    count, ttl = await _hit(redis, key, seconds_until_utc_midnight(now))
    if count > limit:
        raise AppError(
            "quota_exceeded",
            f"Daily import limit of {limit} reached. It resets at 00:00 UTC.",
            429,
            {"Retry-After": str(ttl)},
        )
