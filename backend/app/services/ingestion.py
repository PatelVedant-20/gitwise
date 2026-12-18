"""Moves an ingestion job through its stages.

Placeholder for Phase 4: it only walks the stages and records progress. Phase 5 puts the
real work (download, parse, embed, summarize) behind each stage, in the same order.
"""

import logging
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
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


class IngestError(Exception):
    """A failure with a message that is safe to show to the user."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def describe_failure(exc: BaseException) -> tuple[str, str]:
    """(error_code, user-safe message) for any exception. Never uses str(exc) of unknown errors."""
    if isinstance(exc, IngestError):
        return exc.code, exc.message
    if isinstance(exc, AppError):  # Already written for users, for example GitHub errors.
        return exc.code, exc.message
    if isinstance(exc, RetryableError):
        return "temporarily_unavailable", "A service we depend on is busy. Please try again later."
    return "internal_error", "Indexing failed unexpectedly. Please try again."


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
    job.error_code = None
    job.started_at = datetime.now(UTC)
    repo.status = RepoStatus.INDEXING
    await session.commit()

    for stage, progress in STAGES:
        await _set(session, job, stage, progress)

    job.finished_at = datetime.now(UTC)
    repo.status = RepoStatus.READY
    repo.indexed_at = job.finished_at
    await _set(session, job, JobStage.DONE, 100)


async def fail_job(session: AsyncSession, job_id: int, exc: BaseException) -> None:
    """Record a failure. Safe to call after a rollback; a missing job is ignored.

    The full exception is logged with the job id; only a user-safe code and message
    are stored.
    """
    logger.error("ingest failed", extra={"job_id": job_id}, exc_info=exc)
    code, message = describe_failure(exc)
    await session.rollback()
    job = await session.get(IngestionJob, job_id)
    if job is None:
        return
    job.stage = JobStage.FAILED
    job.error_code = code
    job.error = message[:MAX_ERROR_LENGTH]
    job.finished_at = datetime.now(UTC)
    repo = await session.get(Repository, job.repo_id)
    if repo is not None:
        repo.status = RepoStatus.FAILED
    await session.commit()
