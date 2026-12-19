"""Importing a repository: validate, look it up on GitHub, record it, queue the work.

Nothing is downloaded here. The request only talks to the GitHub API (metadata, SHA,
file count), writes two rows and publishes one task.
"""

import logging
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, Select, delete, exists, func, or_, select, true
from sqlalchemy.dialects.postgresql import aggregate_order_by, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.models import (
    CodeChunk,
    FileNode,
    IngestionJob,
    JobStage,
    Repository,
    RepoStatus,
    RepoSummary,
    User,
    UserRepo,
)
from app.schemas.repo import JobOut, RepoCreate, RepoListItem, RepoOut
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
                await _link(session, user, repo.id)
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


async def _link(session: AsyncSession, user: User, repo_id: int) -> None:
    """Make the repo appear in the user's list. Safe to repeat."""
    await session.execute(
        insert(UserRepo)
        .values(user_id=user.id, repo_id=repo_id)
        .on_conflict_do_nothing(index_elements=[UserRepo.user_id, UserRepo.repo_id])
    )


async def _reuse(
    session: AsyncSession,
    enqueue: EnqueueIngest,
    user: User,
    repo: Repository,
    job: IngestionJob | None,
) -> ImportResult:
    """The (owner, name, sha) row exists already. Link the caller, then decide."""
    await _link(session, user, repo.id)

    if repo.status == RepoStatus.READY:
        if job is None:  # Only seeded or hand-made rows lack a job.
            job = IngestionJob(repo_id=repo.id, stage=JobStage.DONE, progress=100)
            session.add(job)
        elif job.stage == JobStage.FAILED:
            # Parsed fine, but a later stage (embedding) failed. Resume it: the index is kept.
            job.stage = JobStage.EMBEDDING
            job.error = None
            job.error_code = None
            job.finished_at = None
            await session.commit()
            await _enqueue_or_fail(session, enqueue, repo, job)
            return ImportResult(repo, job, queued=True)
        await session.commit()
        return ImportResult(repo, job, queued=False)

    if repo.status != RepoStatus.FAILED:
        # Queued or running, maybe for someone else: share the live job.
        assert job is not None
        await session.commit()
        return ImportResult(repo, job, queued=False)

    # A failed import is retried.
    repo.status = RepoStatus.QUEUED
    if job is None:
        job = IngestionJob(repo_id=repo.id)
        session.add(job)
    job.stage = JobStage.QUEUED
    job.progress = 0
    job.error = None
    job.error_code = None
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
        if repo.status != RepoStatus.READY:  # A parsed repository stays browsable.
            repo.status = RepoStatus.FAILED
        job.stage = JobStage.FAILED
        job.error_code = "queue_unavailable"
        job.error = "Could not queue the import."
        await session.commit()
        raise AppError(
            "queue_unavailable", "Could not queue the import. Please try again.", 503
        ) from None


def _readable_by(user: User) -> ColumnElement[bool]:
    # See ADR-0008: a link to the user, or any user for an already indexed (public) repo.
    linked = exists().where(UserRepo.repo_id == Repository.id, UserRepo.user_id == user.id)
    return or_(linked, Repository.status == RepoStatus.READY)


def _not_found(what: str) -> AppError:
    # 404 for "exists but is not yours" too, so ids do not leak.
    return AppError("not_found", f"{what} not found.", 404)


# Text and data formats that are indexed but are not what people mean by a repo's language.
NON_PROGRAMMING = ("markdown", "json", "yaml", "toml", "text")
LANGUAGES_SHOWN = 3
DESCRIPTION_CHARS = 140
_SENTENCE_END = re.compile(r"(?<=[.!?])\s")


def short_description(summary: str | None) -> str | None:
    """The first sentence of a summary, shortened at a word boundary if it is long."""
    if not summary or not summary.strip():
        return None
    first: str = _SENTENCE_END.split(" ".join(summary.split()), maxsplit=1)[0]
    if len(first) <= DESCRIPTION_CHARS:
        return first
    return first[:DESCRIPTION_CHARS].rsplit(" ", 1)[0].rstrip(",;:") + "\u2026"


def _enriched_select() -> Select[Any]:
    """Repository with its job, chunk count, top languages and the start of its summary.

    The job and summary are joins, the chunk count is a correlated count over an indexed
    column, and the languages come from a lateral subquery, so one statement serves a whole
    page and cost does not grow with the number of repos beyond the page size itself.
    """
    per_language = (
        select(FileNode.language.label("language"), func.sum(FileNode.loc).label("loc"))
        .where(
            FileNode.repo_id == Repository.id,
            FileNode.language.is_not(None),
            FileNode.language.not_in(NON_PROGRAMMING),
            FileNode.loc > 0,
        )
        .group_by(FileNode.language)
        .order_by(func.sum(FileNode.loc).desc(), FileNode.language)
        .limit(LANGUAGES_SHOWN)
        .correlate(Repository)
        .subquery("per_language")
    )
    languages = (
        select(
            func.array_agg(
                aggregate_order_by(per_language.c.language, per_language.c.loc.desc())
            ).label("names")
        )
        .select_from(per_language)
        .lateral("languages")
    )
    chunk_count = (
        select(func.count())
        .select_from(CodeChunk)
        .where(CodeChunk.repo_id == Repository.id)
        .correlate(Repository)
        .scalar_subquery()
    )
    return (
        select(
            Repository,
            IngestionJob,
            chunk_count,
            languages.c.names,
            func.left(RepoSummary.summary, DESCRIPTION_CHARS * 4),
        )
        .outerjoin(IngestionJob, IngestionJob.repo_id == Repository.id)
        .outerjoin(RepoSummary, RepoSummary.repo_id == Repository.id)
        .outerjoin(languages, true())
    )


def _list_item(
    repo: Repository,
    job: IngestionJob | None,
    chunks: int | None,
    names: list[str] | None,
    summary: str | None,
) -> RepoListItem:
    return RepoListItem(
        **RepoOut.model_validate(repo).model_dump(),
        job=JobOut.model_validate(job) if job is not None else None,
        chunk_count=chunks or 0,
        languages=names or [],
        description=short_description(summary),
    )


async def list_repos(
    session: AsyncSession, user: User, limit: int, offset: int
) -> tuple[list[RepoListItem], int]:
    """The user's repos, newest link first, with job, chunk count, languages and description."""
    mine = UserRepo.user_id == user.id
    total = await session.scalar(select(func.count()).select_from(UserRepo).where(mine))
    rows = await session.execute(
        _enriched_select()
        .join(UserRepo, UserRepo.repo_id == Repository.id)
        .where(mine)
        .order_by(UserRepo.created_at.desc(), Repository.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return [_list_item(*row) for row in rows], total or 0


async def get_repo_detail(session: AsyncSession, user: User, repo_id: int) -> RepoListItem:
    """One repo the user can read, in the same shape as a list row."""
    row = (
        await session.execute(
            _enriched_select().where(Repository.id == repo_id, _readable_by(user))
        )
    ).first()
    if row is None:
        raise _not_found("Repository")
    return _list_item(*row)


async def get_repo(session: AsyncSession, user: User, repo_id: int) -> Repository:
    repo = await session.scalar(
        select(Repository).where(Repository.id == repo_id, _readable_by(user))
    )
    if repo is None:
        raise _not_found("Repository")
    return repo


async def unlink_repo(session: AsyncSession, user: User, repo_id: int) -> None:
    """Remove the repo from this user's list. The shared repository row is never touched."""
    result = await session.execute(
        delete(UserRepo).where(UserRepo.user_id == user.id, UserRepo.repo_id == repo_id)
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise _not_found("Repository")
    await session.commit()


async def get_linked_repo(session: AsyncSession, user: User, repo_id: int) -> Repository:
    """A repo the user imported. Reading a public repo someone else indexed is not enough."""
    repo = await session.scalar(
        select(Repository)
        .join(UserRepo, UserRepo.repo_id == Repository.id)
        .where(Repository.id == repo_id, UserRepo.user_id == user.id)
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
