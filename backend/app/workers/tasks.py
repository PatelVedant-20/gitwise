"""Celery task entry points. Thin on purpose: the work lives in services/."""

import asyncio
import logging
import math
import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as aioredis

from app.analysis.registry import RedisVersionCache, registry_client
from app.core.config import get_settings
from app.services import ingestion
from app.services.analysis_run import end_run, read_run_state, run_analysis, schedule_analysis
from app.services.embeddings import EmbeddingProvider, build_embedder
from app.services.github import GitHubClient, build_http_client
from app.services.http_cache import RedisHttpCache
from app.services.ingestion import IngestError, QuotaPaused, RetryableError
from app.services.llm import LLMClient, build_llm
from app.services.progress import JobEvent, publish_event
from app.services.throttle import Throttle, limits_from_settings
from app.workers.celery_app import celery_app
from app.workers.db import task_session
from app.workers.queue import enqueue_analysis

logger = logging.getLogger("app.worker")

MAX_RETRIES = 3
BACKOFF_BASE_SECONDS = 5
BACKOFF_MAX_SECONDS = 300
# A paused job comes back after the throttle's retry-after, but never later than this. Redis
# redelivers tasks that wait longer than the broker's visibility timeout (1 hour), so a long
# quota reset is waited out in several short pauses instead of one long one.
MAX_PAUSE_SECONDS = 1800
MIN_PAUSE_SECONDS = 30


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


def pause_seconds(retry_after: float) -> int:
    """How long a quota-paused job sleeps: the throttle's retry-after, bounded, with jitter."""
    seconds = min(max(math.ceil(retry_after), MIN_PAUSE_SECONDS), MAX_PAUSE_SECONDS)
    return int(seconds * random.uniform(1.0, 1.15))


def _embedder(redis: aioredis.Redis) -> EmbeddingProvider | None:
    """The real embedding provider, or None when EMBED_MODEL is not configured."""
    settings = get_settings()
    if not settings.embed_model:
        return None
    return build_embedder(settings, Throttle(redis, limits_from_settings(settings)))


def _llm(redis: aioredis.Redis) -> LLMClient | None:
    """The model client, or None when LLM_MODEL is not configured."""
    settings = get_settings()
    if not settings.llm_model:
        return None
    return build_llm(settings, Throttle(redis, limits_from_settings(settings)))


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
            embedder=_embedder(redis),
            llm=_llm(redis),
        )


async def _analyze(repo_id: int) -> None:
    settings = get_settings()
    http = build_http_client(settings)
    try:
        async with task_session() as session, _redis() as redis:
            github = GitHubClient(http, RedisHttpCache(redis))
            async with registry_client(RedisVersionCache(redis)) as registry:
                await run_analysis(
                    session, redis, github, registry, repo_id, settings, llm=_llm(redis)
                )
    finally:
        await http.aclose()


async def _fail(job_id: int, exc: BaseException) -> None:
    async with task_session() as session, _redis() as redis:
        await ingestion.fail_job(session, job_id, exc, _publisher(redis, job_id))


# Celery ships no types, so mypy sees its decorators as untyped.
# No Celery limit here: the retry budgets (transient errors and quota pauses) are checked below.
@celery_app.task(bind=True, name="ingest_repo", max_retries=None)  # type: ignore[untyped-decorator]
def ingest_repo(self: Any, job_id: int, pauses: int = 0) -> None:
    """Index one repository. Idempotent, because acks_late can deliver it twice.

    `pauses` counts how often the job waited for embedding quota. Those waits are not failures,
    so they have their own budget and do not use up the retries for transient errors.
    """
    try:
        asyncio.run(_process(job_id))
    except QuotaPaused as pause:
        if pauses >= get_settings().embed_max_pauses:
            asyncio.run(
                _fail(
                    job_id,
                    IngestError(
                        "quota_exhausted",
                        "The AI quota stayed used up, so search could not be prepared. "
                        "The code can still be browsed. Try importing it again later.",
                    ),
                )
            )
            return
        raise self.retry(
            exc=pause,
            args=[job_id, pauses + 1],
            countdown=pause_seconds(pause.retry_after),
        ) from pause
    except RetryableError as exc:
        transient = self.request.retries - pauses
        if transient < MAX_RETRIES:
            raise self.retry(
                exc=exc,
                args=[job_id, pauses],
                countdown=backoff_seconds(transient),
            ) from exc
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
