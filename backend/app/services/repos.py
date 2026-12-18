"""Importing a repository: validate, look it up on GitHub, record it, queue the work.

Nothing is downloaded here. The request only talks to the GitHub API (metadata, SHA,
file count), writes two rows and publishes one task.
"""

import logging
from dataclasses import dataclass

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.models import IngestionJob, JobStage, Repository, RepoStatus, User
from app.schemas.repo import RepoCreate
from app.services.github import GitHubClient
from app.workers.queue import EnqueueIngest

logger = logging.getLogger("app.repos")


@dataclass(frozen=True)
class ImportResult:
    repo: Repository
    job: IngestionJob
    # False when nothing new was published: already indexed, or already in flight.
    queued: bool


async def import_repo(
    session: AsyncSession,
    github: GitHubClient,
    enqueue: EnqueueIngest,
    settings: Settings,
    user: User,
    body: RepoCreate,
) -> ImportResult:
    owner, name = body.owner_and_name

    meta = await github.get_repo_metadata(owner, name)
    max_kb = settings.max_repo_size_mb * 1024
    if meta.size_kb > max_kb:
        raise AppError(
            "repo_too_large",
            f"This repository is {meta.size_kb // 1024} MB. The limit is "
            f"{settings.max_repo_size_mb} MB.",
            422,
        )
    sha = await github.get_latest_sha(meta.owner, meta.name, meta.default_branch)

    existing = await _find(session, meta.owner, meta.name, sha)
    if existing is None:
        tree = await github.get_tree(meta.owner, meta.name, sha)
        if tree.truncated or tree.file_count > settings.max_repo_files:
            shown = f"more than {settings.max_repo_files}" if tree.truncated else tree.file_count
            raise AppError(
                "repo_too_large",
                f"This repository has {shown} files. The limit is {settings.max_repo_files}.",
                422,
            )
        repo = Repository(
            user_id=user.id,
            owner=meta.owner,
            name=meta.name,
            default_branch=meta.default_branch,
            commit_sha=sha,
            status=RepoStatus.QUEUED,
            size_kb=meta.size_kb,
            file_count=tree.file_count,
        )
        try:
            # A savepoint, so losing a race on the unique constraint leaves the
            # session usable.
            async with session.begin_nested():
                session.add(repo)
                await session.flush()
                job = IngestionJob(repo_id=repo.id, stage=JobStage.QUEUED, progress=0)
                session.add(job)
                await session.flush()
        except IntegrityError:
            existing = await _find(session, meta.owner, meta.name, sha)
            if existing is None:
                raise
        else:
            await session.commit()
            await _enqueue_or_fail(session, enqueue, repo, job)
            return ImportResult(repo, job, queued=True)

    return await _reuse(session, enqueue, user, *existing)


async def _find(
    session: AsyncSession, owner: str, name: str, sha: str
) -> tuple[Repository, IngestionJob | None] | None:
    repo = await session.scalar(
        select(Repository).where(
            Repository.owner == owner, Repository.name == name, Repository.commit_sha == sha
        )
    )
    if repo is None:
        return None
    job = await session.scalar(select(IngestionJob).where(IngestionJob.repo_id == repo.id))
    return repo, job


async def _reuse(
    session: AsyncSession,
    enqueue: EnqueueIngest,
    user: User,
    repo: Repository,
    job: IngestionJob | None,
) -> ImportResult:
    """The (owner, name, sha) row exists already. Decide what to do with it."""
    if repo.status == RepoStatus.READY:
        if job is None:  # Only seeded or hand-made rows lack a job.
            job = IngestionJob(repo_id=repo.id, stage=JobStage.DONE, progress=100)
            session.add(job)
            await session.commit()
        return ImportResult(repo, job, queued=False)

    if repo.status != RepoStatus.FAILED and repo.user_id != user.id:
        raise AppError(
            "import_in_progress",
            "Someone else is importing this commit right now. Try again in a minute.",
            409,
        )
    if repo.status != RepoStatus.FAILED:
        # Same user, still queued or running: hand back the live job.
        assert job is not None
        return ImportResult(repo, job, queued=False)

    # A failed import is retried, and the retrying user takes it over.
    repo.status = RepoStatus.QUEUED
    repo.user_id = user.id
    if job is None:
        job = IngestionJob(repo_id=repo.id)
        session.add(job)
    job.stage = JobStage.QUEUED
    job.progress = 0
    job.error = None
    job.started_at = None
    job.finished_at = None
    await session.commit()
    await _enqueue_or_fail(session, enqueue, repo, job)
    return ImportResult(repo, job, queued=True)


async def _enqueue_or_fail(
    session: AsyncSession, enqueue: EnqueueIngest, repo: Repository, job: IngestionJob
) -> None:
    # The rows are committed first, so the worker is sure to find the job.
    try:
        await enqueue(job.id)
    except Exception:
        logger.exception("could not enqueue ingest task", extra={"job_id": job.id})
        repo.status = RepoStatus.FAILED
        job.stage = JobStage.FAILED
        job.error = "Could not queue the import."
        await session.commit()
        raise AppError(
            "queue_unavailable", "Could not queue the import. Please try again.", 503
        ) from None


def _readable_by(user: User) -> ColumnElement[bool]:
    # See ADR-0008: owners, plus anyone for an already indexed (public) repo.
    return or_(Repository.user_id == user.id, Repository.status == RepoStatus.READY)


def _not_found(what: str) -> AppError:
    # 404 for "exists but is not yours" too, so ids do not leak.
    return AppError("not_found", f"{what} not found.", 404)


async def list_repos(
    session: AsyncSession, user: User, limit: int, offset: int
) -> tuple[list[Repository], int]:
    mine = Repository.user_id == user.id
    total = await session.scalar(select(func.count()).select_from(Repository).where(mine))
    rows = await session.scalars(
        select(Repository)
        .where(mine)
        .order_by(Repository.created_at.desc(), Repository.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(rows), total or 0


async def get_repo(session: AsyncSession, user: User, repo_id: int) -> Repository:
    repo = await session.scalar(
        select(Repository).where(Repository.id == repo_id, _readable_by(user))
    )
    if repo is None:
        raise _not_found("Repository")
    return repo


async def get_job(session: AsyncSession, user: User, job_id: int) -> IngestionJob:
    job = await session.scalar(
        select(IngestionJob)
        .join(Repository, Repository.id == IngestionJob.repo_id)
        .where(IngestionJob.id == job_id, _readable_by(user))
    )
    if job is None:
        raise _not_found("Job")
    return job
