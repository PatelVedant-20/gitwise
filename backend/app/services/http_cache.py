"""Remembers GitHub responses by ETag, so repeat requests can be answered with a 304.

A 304 does not count against GitHub's rate limit. Only public data goes through the client,
so one cache is shared by every user. A broken cache must never break an analysis.
"""

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Protocol

from redis.asyncio import Redis

logger = logging.getLogger("app.http_cache")

PREFIX = "ghcache:"
TTL_SECONDS = 7 * 24 * 3600


@dataclass(frozen=True)
class CachedResponse:
    etag: str
    body: str


class HttpCache(Protocol):
    async def get(self, key: str) -> CachedResponse | None: ...

    async def set(self, key: str, value: CachedResponse) -> None: ...


def cache_key(path: str, params: dict[str, str] | None) -> str:
    raw = json.dumps([path, sorted((params or {}).items())])
    return hashlib.sha256(raw.encode()).hexdigest()


class RedisHttpCache:
    def __init__(self, redis: Redis, ttl_seconds: int = TTL_SECONDS) -> None:
        self._redis = redis
        self._ttl = ttl_seconds

    async def get(self, key: str) -> CachedResponse | None:
        try:
            raw = await self._redis.get(PREFIX + key)
            if raw is None:
                return None
            data = json.loads(raw)
            return CachedResponse(etag=data["etag"], body=data["body"])
        except Exception:  # noqa: BLE001 - a cache miss is always a safe answer
            logger.warning("http cache read failed", exc_info=True)
            return None

    async def set(self, key: str, value: CachedResponse) -> None:
        try:
            payload = json.dumps({"etag": value.etag, "body": value.body})
            await self._redis.set(PREFIX + key, payload, ex=self._ttl)
        except Exception:  # noqa: BLE001
            logger.warning("http cache write failed", exc_info=True)
