"""Moves an ingestion job through its stages.

Placeholder for Phase 4: it only walks the stages and records progress. Phase 5 puts the
real work (download, parse, embed, summarize) behind each stage, in the same order.
"""

import logging
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IngestionJob, JobStage, Repository, RepoStatus

logger = logging.getLogger("app.ingestion")

MAX_ERROR_LENGTH = 500

# (stage, progress once the stage starts)
STAGES: list[tuple[JobStage, int]] = [
    (JobStage.DOWNLOADING, 10),
    (JobStage.PARSING, 35),
    (JobStage.EMBEDDING, 60),
    (JobStage.SUMMARIZING, 85),
]


class RetryableError(Exception):
    """A temporary failure (a rate limit, a dropped connection). The task retries it."""


async def _set(session: AsyncSession, job: IngestionJob, stage: JobStage, progress: int) -> None:
    job.stage = stage
    job.progress = progress
    await session.commit()  # Committed each step, so GET /jobs shows live progress.


async def process_job(session: AsyncSession, job_id: int) -> None:
    job = await session.get(IngestionJob, job_id)
    if job is None:
        logger.warning("job not found, dropping task", extra={"job_id": job_id})
        return
    if job.stage == JobStage.DONE:
        return  # Redelivered after finishing: nothing to do.

    repo = await session.get(Repository, job.repo_id)
    assert repo is not None  # Guaranteed by the foreign key.
    job.error = None
    job.started_at = datetime.now(UTC)
    repo.status = RepoStatus.INDEXING
    await session.commit()

    for stage, progress in STAGES:
        await _set(session, job, stage, progress)

    job.finished_at = datetime.now(UTC)
    repo.status = RepoStatus.READY
    repo.indexed_at = job.finished_at
    await _set(session, job, JobStage.DONE, 100)


async def fail_job(session: AsyncSession, job_id: int, message: str) -> None:
    """Record a failure. Safe to call after a rollback; a missing job is ignored."""
    await session.rollback()
    job = await session.get(IngestionJob, job_id)
    if job is None:
        return
    job.stage = JobStage.FAILED
    job.error = message[:MAX_ERROR_LENGTH]
    job.finished_at = datetime.now(UTC)
    repo = await session.get(Repository, job.repo_id)
    if repo is not None:
        repo.status = RepoStatus.FAILED
    await session.commit()
