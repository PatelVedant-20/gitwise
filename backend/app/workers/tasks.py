"""Celery task entry points. Thin on purpose: the work lives in services/."""

import asyncio
import logging
import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as aioredis

from app.analysis.registry import RedisVersionCache, registry_client
from app.core.config import get_settings
from app.services import ingestion
from app.services.analysis_run import end_run, read_run_state, run_analysis, schedule_analysis
from app.services.github import GitHubClient, build_http_client
from app.services.http_cache import RedisHttpCache
from app.services.ingestion import RetryableError
from app.services.progress import JobEvent, publish_event
from app.workers.celery_app import celery_app
from app.workers.db import task_session
from app.workers.queue import enqueue_analysis

logger = logging.getLogger("app.worker")

MAX_RETRIES = 3
BACKOFF_BASE_SECONDS = 5
BACKOFF_MAX_SECONDS = 300


def backoff_seconds(retries: int) -> int:
    """Exponential backoff with jitter: about 5s, 10s, 20s ... capped at 5 minutes."""
    delay = min(BACKOFF_BASE_SECONDS * 2**retries, BACKOFF_MAX_SECONDS)
    return int(delay * random.uniform(0.75, 1.25))


@asynccontextmanager
async def _redis() -> AsyncIterator[aioredis.Redis]:
    """One Redis client per task run, closed when the run ends."""
    redis = aioredis.from_url(get_settings().redis_url, decode_responses=True)
    try:
        yield redis
    finally:
        await redis.aclose()


def _publisher(redis: aioredis.Redis, job_id: int) -> ingestion.Publish:
    """Progress events go to Redis."""

    async def publish(event: JobEvent) -> None:
        await publish_event(redis, job_id, event)

    return publish


async def _process(job_id: int) -> None:
    async with task_session() as session, _redis() as redis:

        async def schedule(repo_id: int) -> None:
            # Analyses that need GitHub history run on their own queue, after the index is done.
            await schedule_analysis(redis, enqueue_analysis, repo_id)

        await ingestion.process_job(
            session,
            job_id,
            get_settings(),
            _publisher(redis, job_id),
            registry_cache=RedisVersionCache(redis),
            schedule_analysis=schedule,
        )


async def _analyze(repo_id: int) -> None:
    settings = get_settings()
    http = build_http_client(settings)
    try:
        async with task_session() as session, _redis() as redis:
            github = GitHubClient(http, RedisHttpCache(redis))
            async with registry_client(RedisVersionCache(redis)) as registry:
                await run_analysis(session, redis, github, registry, repo_id, settings)
    finally:
        await http.aclose()


async def _fail(job_id: int, exc: BaseException) -> None:
    async with task_session() as session, _redis() as redis:
        await ingestion.fail_job(session, job_id, exc, _publisher(redis, job_id))


# Celery ships no types, so mypy sees its decorators as untyped.
@celery_app.task(bind=True, name="ingest_repo", max_retries=MAX_RETRIES)  # type: ignore[untyped-decorator]
def ingest_repo(self: Any, job_id: int) -> None:
    """Index one repository. Idempotent, because acks_late can deliver it twice."""
    try:
        asyncio.run(_process(job_id))
    except RetryableError as exc:
        if self.request.retries < MAX_RETRIES:
            raise self.retry(exc=exc, countdown=backoff_seconds(self.request.retries)) from exc
        asyncio.run(_fail(job_id, exc))
    except Exception as exc:
        asyncio.run(_fail(job_id, exc))


@celery_app.task(name="analyze_repo", max_retries=0)  # type: ignore[untyped-decorator]
def analyze_repo(repo_id: int) -> None:
    """Recompute a repository's analyses. A failure is recorded in the run state, not retried:
    the user can run it again, and a retry would only repeat the same GitHub calls."""
    try:
        asyncio.run(_analyze(repo_id))
    except Exception:
        logger.error("analysis task crashed", extra={"repo_id": repo_id}, exc_info=True)
        asyncio.run(_mark_crashed(repo_id))


async def _mark_crashed(repo_id: int) -> None:
    async with _redis() as redis:
        state = await read_run_state(redis, repo_id)
        if state is not None:
            await end_run(redis, repo_id, state, "failed", "internal_error")
