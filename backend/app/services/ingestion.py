"""Runs the ingestion pipeline for one job: download, parse, chunk, graph.

The embedding and summarizing stages are no-ops until Phase 6; they stay in the stage list
so the job and the progress bar already have their final shape.
"""

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.complexity import measure_file
from app.analysis.registry import VersionCache, registry_client
from app.core.config import Settings
from app.models import IngestionJob, JobStage, Repository, RepoStatus
from app.services.complexity import run_complexity_report
from app.services.download import repo_snapshot
from app.services.filters import FilterStats, SourceText, iter_source_files
from app.services.graph import ImportRef, extract_imports
from app.services.ingest_errors import IngestError, RetryableError, describe_failure
from app.services.languages import grammar_for_path, language_for_path
from app.services.parser import Chunk, chunk_file, parse_text
from app.services.progress import JobEvent
from app.services.retention import prune_older_snapshots
from app.services.risk import ScanCollector, run_risk_report
from app.services.store import IndexWriter, clear_index, write_edges

logger = logging.getLogger("app.ingestion")

__all__ = ["IngestError", "RetryableError", "describe_failure", "fail_job", "process_job"]

MAX_ERROR_LENGTH = 500

# Progress at the start of each step. Parsing fills the range between PARSE_START and
# PARSE_END as files are processed.
DOWNLOAD_START = 5
PARSE_START = 20
PARSE_END = 80
GRAPH = 85
EMBEDDING = 90
SUMMARIZING = 95

Publish = Callable[[JobEvent], Awaitable[None]]


async def _noop_publish(event: JobEvent) -> None:
    return None


class _Progress:
    """Writes progress to the job row first, then announces it. Only forward moves count."""

    def __init__(self, session: AsyncSession, job: IngestionJob, publish: Publish) -> None:
        self._session = session
        self._job = job
        self._publish = publish

    async def set(self, stage: JobStage, progress: int) -> None:
        progress = max(self._job.progress, min(progress, 100))
        if stage == self._job.stage and progress == self._job.progress:
            return
        self._job.stage = stage
        self._job.progress = progress
        await self._session.commit()  # Committed, so GET /jobs shows the same thing.
        await self._publish(JobEvent(stage=stage.value, progress=progress))


async def process_job(
    session: AsyncSession,
    job_id: int,
    settings: Settings,
    publish: Publish = _noop_publish,
    registry_cache: VersionCache | None = None,
    schedule_analysis: Callable[[int], Awaitable[object]] | None = None,
) -> None:
    job = await session.get(IngestionJob, job_id)
    if job is None:
        logger.warning("job not found, dropping task", extra={"job_id": job_id})
        return
    if job.stage == JobStage.DONE:
        return  # Redelivered after finishing: nothing to do.
    repo = await session.get(Repository, job.repo_id)
    assert repo is not None  # Guaranteed by the foreign key.

    # A retry starts clean: drop whatever a previous attempt left behind.
    await clear_index(session, repo.id)
    job.stage = JobStage.QUEUED
    job.progress = 0
    job.error = None
    job.error_code = None
    job.started_at = datetime.now(UTC)
    repo.status = RepoStatus.INDEXING
    await session.commit()
    progress = _Progress(session, job, publish)

    await progress.set(JobStage.DOWNLOADING, DOWNLOAD_START)
    async with repo_snapshot(repo.owner, repo.name, repo.commit_sha, settings) as root:
        await progress.set(JobStage.PARSING, PARSE_START)
        writer, scan = await _index_files(session, repo, root, progress)
        await progress.set(JobStage.PARSING, GRAPH)
        edges = await write_edges(session, writer.file_ids, writer.imports)
    # The temp folder is gone from here on, whatever happened above.

    logger.info(
        "repository indexed",
        extra={
            "job_id": job_id,
            "files": writer.files_written,
            "chunks": writer.chunks_written,
            "edges": edges,
        },
    )
    repo.file_count = writer.files_written
    await session.commit()

    # Phase 6 fills these in: embeddings, then the AI summary.
    await progress.set(JobStage.EMBEDDING, EMBEDDING)
    await progress.set(JobStage.SUMMARIZING, SUMMARIZING)

    job.finished_at = datetime.now(UTC)
    repo.status = RepoStatus.READY
    repo.indexed_at = job.finished_at
    await progress.set(JobStage.DONE, 100)

    # Housekeeping after success. A failure here must not turn a good index into a failed job.
    try:
        await run_complexity_report(session, repo.id)
    except Exception:
        await session.rollback()
        logger.warning("complexity report failed", extra={"job_id": job_id}, exc_info=True)
    try:
        async with registry_client(registry_cache) as registry:
            await run_risk_report(session, repo.id, scan, registry)
    except Exception:
        await session.rollback()
        logger.warning("risk report failed", extra={"job_id": job_id}, exc_info=True)
    try:
        await prune_older_snapshots(session, repo)
    except Exception:
        await session.rollback()
        logger.warning("pruning failed", extra={"job_id": job_id}, exc_info=True)
    if schedule_analysis is not None:
        try:
            await schedule_analysis(repo.id)
        except Exception:
            logger.warning("could not queue analysis", extra={"job_id": job_id}, exc_info=True)


async def _index_files(
    session: AsyncSession, repo: Repository, root: Path, progress: _Progress
) -> tuple[IndexWriter, ScanCollector]:
    writer = IndexWriter(session, repo.id)
    scan = ScanCollector()
    expected = max(repo.file_count, 1)  # The file count GitHub reported at import time.
    stats = FilterStats()
    seen = 0
    for source in iter_source_files(root, stats):
        chunks, refs = _analyse(source)
        complexity = measure_file(source.path, source.text).max_ccn
        scan.add_file(source.path, source.text)
        await writer.add(source, language_for_path(source.path), chunks, refs, complexity)
        seen += 1
        if seen % 25 == 0:
            fraction = min(seen / expected, 1.0)
            await progress.set(
                JobStage.PARSING, PARSE_START + int((PARSE_END - PARSE_START) * fraction)
            )
    await writer.flush()
    return writer, scan


def _analyse(source: SourceText) -> tuple[list[Chunk], list[ImportRef]]:
    """Chunks and imports for one file, parsing it once. One bad file never stops the run."""
    tree = None
    grammar = grammar_for_path(source.path)
    try:
        if grammar is not None:
            tree = parse_text(grammar, source.text)
        return (
            chunk_file(source.path, source.text, tree),
            extract_imports(source.path, source.text, tree),
        )
    except Exception:
        logger.warning("analysis failed for a file", extra={"path": source.path}, exc_info=True)
        # Fall back to plain line windows, so the file is still searchable.
        return chunk_file("fallback.txt", source.text), []


async def fail_job(
    session: AsyncSession, job_id: int, exc: BaseException, publish: Publish = _noop_publish
) -> None:
    """Record a failure. Safe to call after a rollback; a missing job is ignored.

    The full exception is logged with the job id; only a user-safe code and message
    are stored and published.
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
    await publish(JobEvent(stage="failed", progress=job.progress, error_code=code, error=job.error))
