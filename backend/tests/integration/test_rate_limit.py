from datetime import UTC, datetime

import pytest
import redis.asyncio as aioredis
from fastapi import Depends, FastAPI
from httpx import AsyncClient

from app.core.errors import AppError
from app.core.rate_limit import consume_import_quota, rate_limit
from tests.tokens import auth_headers


@pytest.fixture
def limited_app(app: FastAPI) -> FastAPI:
    @app.get("/limited", dependencies=[Depends(rate_limit("test", 2, 60))])
    async def limited() -> dict[str, bool]:
        return {"ok": True}

    return app


async def test_third_call_is_429_with_retry_after(
    limited_app: FastAPI, client: AsyncClient
) -> None:
    headers = auth_headers(github_id=11)
    assert (await client.get("/limited", headers=headers)).status_code == 200
    assert (await client.get("/limited", headers=headers)).status_code == 200
    blocked = await client.get("/limited", headers=headers)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(blocked.headers["Retry-After"]) <= 60


async def test_limits_are_per_user(limited_app: FastAPI, client: AsyncClient) -> None:
    for _ in range(3):
        await client.get("/limited", headers=auth_headers(github_id=12))
    other = await client.get("/limited", headers=auth_headers(github_id=13))
    assert other.status_code == 200


async def test_limited_route_still_needs_a_session(
    limited_app: FastAPI, client: AsyncClient
) -> None:
    assert (await client.get("/limited")).status_code == 401


async def test_counter_always_has_a_ttl(
    limited_app: FastAPI, client: AsyncClient, redis_client: aioredis.Redis
) -> None:
    await client.get("/limited", headers=auth_headers(github_id=14))
    keys = [key async for key in redis_client.scan_iter("rl:test:*")]
    assert len(keys) == 1
    assert 0 < await redis_client.ttl(keys[0]) <= 60


async def test_quota_blocks_after_limit(redis_client: aioredis.Redis) -> None:
    now = datetime(2026, 12, 18, 23, 0, 0, tzinfo=UTC)
    await consume_import_quota(redis_client, 1, 2, now)
    await consume_import_quota(redis_client, 1, 2, now)
    with pytest.raises(AppError) as info:
        await consume_import_quota(redis_client, 1, 2, now)
    assert info.value.code == "quota_exceeded"
    assert info.value.status == 429
    assert info.value.headers["Retry-After"] == "3600"


async def test_quota_resets_on_the_next_utc_day(redis_client: aioredis.Redis) -> None:
    today = datetime(2026, 12, 18, 23, 0, 0, tzinfo=UTC)
    tomorrow = datetime(2026, 12, 19, 0, 0, 1, tzinfo=UTC)
    await consume_import_quota(redis_client, 1, 1, today)
    await consume_import_quota(redis_client, 1, 1, tomorrow)


async def test_quota_is_per_user(redis_client: aioredis.Redis) -> None:
    await consume_import_quota(redis_client, 1, 1)
    await consume_import_quota(redis_client, 2, 1)
