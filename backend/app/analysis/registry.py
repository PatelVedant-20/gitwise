"""Latest-version lookups on the npm and PyPI registries.

The only module allowed to call a package registry (the other network modules are
services/github.py and services/download.py). Package names come from untrusted manifests,
so a name is validated before it goes into a URL, and registry hosts are fixed. Every
failure becomes "unknown" (None): a missing registry must never fail an analysis.
"""

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from typing import Protocol
from urllib.parse import quote

import httpx
from redis.asyncio import Redis

from app.analysis.manifests import Ecosystem

logger = logging.getLogger("app.registry")

NPM_URL = "https://registry.npmjs.org"
PYPI_URL = "https://pypi.org/pypi"

CACHE_TTL_SECONDS = 6 * 3600
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_VERSION_LENGTH = 64
CONCURRENCY = 8
# After this many network failures in a row the registry is considered down for this run.
CIRCUIT_BREAKER_FAILURES = 5

_NPM_NAME = re.compile(r"(@[a-z0-9~-][a-z0-9._~-]*/)?[a-z0-9~-][a-z0-9._~-]*")
_PYPI_NAME = re.compile(r"[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?")
_SEPARATORS = re.compile(r"[-_.]+")

Package = tuple[Ecosystem, str]


def normalize(ecosystem: Ecosystem, name: str) -> str | None:
    """The registry's canonical spelling, or None if `name` cannot be a package name."""
    if len(name) > 214:
        return None
    # fullmatch, not match: `$` would also accept a trailing newline.
    if ecosystem == "npm":
        return name if _NPM_NAME.fullmatch(name) else None
    if not _PYPI_NAME.fullmatch(name):
        return None
    return _SEPARATORS.sub("-", name).lower()  # PEP 503


class VersionCache(Protocol):
    async def get(self, key: str) -> str | None: ...

    async def set(self, key: str, version: str) -> None: ...


class RedisVersionCache:
    """Shares lookups between analyses. Cache errors are logged and ignored."""

    def __init__(self, redis: Redis, ttl_seconds: int = CACHE_TTL_SECONDS) -> None:
        self._redis = redis
        self._ttl = ttl_seconds

    async def get(self, key: str) -> str | None:
        try:
            value = await self._redis.get(f"registry:{key}")
        except Exception:  # noqa: BLE001 - a miss is always a safe answer
            logger.warning("registry cache read failed", exc_info=True)
            return None
        return value if isinstance(value, str) else None

    async def set(self, key: str, version: str) -> None:
        try:
            await self._redis.set(f"registry:{key}", version, ex=self._ttl)
        except Exception:  # noqa: BLE001
            logger.warning("registry cache write failed", exc_info=True)


class RegistryClient:
    def __init__(self, http: httpx.AsyncClient, cache: VersionCache | None = None) -> None:
        self._http = http
        self._cache = cache
        self._failures = 0

    async def latest_version(self, ecosystem: Ecosystem, name: str) -> str | None:
        canonical = normalize(ecosystem, name)
        if canonical is None:
            return None
        key = f"{ecosystem}:{canonical}"
        if self._cache is not None:
            cached = await self._cache.get(key)
            if cached:
                return cached
        if self._failures >= CIRCUIT_BREAKER_FAILURES:
            return None
        version = await self._fetch(ecosystem, canonical)
        if version and self._cache is not None:
            await self._cache.set(key, version)
        return version

    async def lookup_many(
        self, packages: Iterable[Package], *, budget_seconds: float = 30.0
    ) -> dict[Package, str | None]:
        """Latest versions for many packages. Whatever is not done within the budget is None."""
        wanted = list(dict.fromkeys(packages))
        results: dict[Package, str | None] = dict.fromkeys(wanted)
        semaphore = asyncio.Semaphore(CONCURRENCY)

        async def look(package: Package) -> None:
            async with semaphore:
                results[package] = await self.latest_version(*package)

        try:
            async with asyncio.timeout(budget_seconds):
                await asyncio.gather(*(look(package) for package in wanted))
        except TimeoutError:
            logger.warning("registry lookups ran out of time", extra={"packages": len(wanted)})
        return results

    async def _fetch(self, ecosystem: Ecosystem, name: str) -> str | None:
        if ecosystem == "npm":
            # `/latest` is a small document; the package root lists every release.
            url = f"{NPM_URL}/{quote(name, safe='@')}/latest"
        else:
            url = f"{PYPI_URL}/{quote(name, safe='')}/json"
        try:
            body = await self._read(url)
        except Exception as exc:  # noqa: BLE001 - whatever goes wrong here means "unknown"
            self._failures += 1
            logger.warning("registry request failed", extra={"error": type(exc).__name__})
            return None
        if body is None:
            return None
        self._failures = 0
        try:
            data = json.loads(body)
            version = data["version"] if ecosystem == "npm" else data["info"]["version"]
        except (ValueError, KeyError, TypeError):
            return None
        if isinstance(version, str) and 0 < len(version) <= MAX_VERSION_LENGTH:
            return version
        return None

    async def _read(self, url: str) -> bytes | None:
        """The body of a 200 response, at most MAX_RESPONSE_BYTES. Other outcomes are None."""
        async with self._http.stream("GET", url) as response:
            if response.status_code != 200:
                return None
            body = bytearray()
            async for part in response.aiter_bytes():
                body.extend(part)
                if len(body) > MAX_RESPONSE_BYTES:
                    return None
            return bytes(body)


@asynccontextmanager
async def registry_client(cache: VersionCache | None = None) -> AsyncIterator[RegistryClient]:
    # Redirects stay off: the two registry hosts are fixed and never need them.
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(5.0, connect=3.0),
        headers={"User-Agent": "gitwise", "Accept": "application/json"},
        follow_redirects=False,
    ) as http:
        yield RegistryClient(http, cache)
