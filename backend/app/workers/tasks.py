"""Celery task entry points. Thin on purpose: the work lives in services/."""

import asyncio
import logging
import random
from typing import Any

from app.services import ingestion
from app.services.ingestion import RetryableError
from app.workers.celery_app import celery_app
from app.workers.db import task_session

logger = logging.getLogger("app.worker")

MAX_RETRIES = 3
BACKOFF_BASE_SECONDS = 5
BACKOFF_MAX_SECONDS = 300


def backoff_seconds(retries: int) -> int:
    """Exponential backoff with jitter: about 5s, 10s, 20s ... capped at 5 minutes."""
    delay = min(BACKOFF_BASE_SECONDS * 2**retries, BACKOFF_MAX_SECONDS)
    return int(delay * random.uniform(0.75, 1.25))


async def _process(job_id: int) -> None:
    async with task_session() as session:
        await ingestion.process_job(session, job_id)


async def _fail(job_id: int, message: str) -> None:
    async with task_session() as session:
        await ingestion.fail_job(session, job_id, message)


# Celery ships no types, so mypy sees its decorators as untyped.
@celery_app.task(bind=True, name="ingest_repo", max_retries=MAX_RETRIES)  # type: ignore[untyped-decorator]
def ingest_repo(self: Any, job_id: int) -> None:
    """Index one repository. Idempotent, because acks_late can deliver it twice."""
    try:
        asyncio.run(_process(job_id))
    except RetryableError as exc:
        if self.request.retries < MAX_RETRIES:
            raise self.retry(exc=exc, countdown=backoff_seconds(self.request.retries)) from exc
        logger.error("ingest gave up after retries", extra={"job_id": job_id})
        asyncio.run(_fail(job_id, f"Gave up after {MAX_RETRIES} retries: {exc}"))
    except Exception as exc:
        logger.exception("ingest failed", extra={"job_id": job_id})
        asyncio.run(_fail(job_id, f"{type(exc).__name__}: {exc}"))
