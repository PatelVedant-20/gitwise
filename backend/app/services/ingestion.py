"""Runs the ingestion pipeline for one job: download, parse, chunk, graph, embed.

The repository becomes `ready` (browsable) as soon as parsing and the graph are stored.
Embedding then runs on its own and can pause for hours when the free quota is used up; the
job stays in the `embedding` stage with a waiting notice until it finishes (ADR-0012). A run
that finds its job already in `embedding` skips the download and parse and carries on.
The summarizing stage stores the stack and run steps (read from manifests), asks the model for
a short overview, and builds the architecture groups with model-written labels. It never
fails the job: without a model the overview is just missing.
"""

import logging
import math
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.complexity import measure_file
from app.analysis.registry import VersionCache, registry_client
from app.core.config import Settings
from app.models import IngestionJob, JobStage, Repository, RepoStatus
from app.services.architecture import generate_architecture
from app.services.complexity import run_complexity_report
from app.services.download import repo_snapshot
from app.services.embed_policy import apply_embedding_policy
from app.services.embedding_stage import embed_pending, reuse_embeddings
from app.services.embeddings import EmbeddingProvider
from app.services.filters import FilterStats, SourceText, iter_source_files
from app.services.graph import ImportRef, extract_imports
from app.services.ingest_errors import (
    EmbeddingStageError,
    IngestError,
    QuotaPaused,
    RetryableError,
    describe_failure,
)
from app.services.languages import grammar_for_path, language_for_path
from app.services.llm import LLMClient
from app.services.parser import Chunk, chunk_file, parse_text
from app.services.progress import JobEvent, job_event
from app.services.prompts import RepoRef
from app.services.retention import prune_older_snapshots
from app.services.risk import ScanCollector, run_risk_report
from app.services.store import IndexWriter, clear_index, write_edges
from app.services.summary import generate_summary

logger = logging.getLogger("app.ingestion")

__all__ = [
    "EmbeddingStageError",
    "IngestError",
    "QuotaPaused",
    "RetryableError",
    "describe_failure",
    "fail_job",
    "process_job",
]

MAX_ERROR_LENGTH = 500

# Progress at the start of each step. Parsing fills the range between PARSE_START and
# PARSE_END as files are processed.
DOWNLOAD_START = 5
PARSE_START = 20
PARSE_END = 80
GRAPH = 85
# Embedding fills the range from EMBED_START to EMBED_END as chunks are embedded. It starts
# one above GRAPH so that progress rises with every event, including the stage change.
EMBED_START = GRAPH + 1
EMBED_END = 94
SUMMARIZING = 95

WAITING_CODE = "waiting_for_quota"
WAITING_MESSAGE = (
    "Waiting for the free AI quota to reset. You can browse the code now; "
    "search will be ready automatically."
)

DAILY_BUCKET = "rpd"


def _duration(seconds: float) -> str:
    """ "about 5 minutes", "about 1 hour 12 minutes": rounded up to a whole minute."""
    minutes = max(1, math.ceil(seconds / 60))
    hours, rest = divmod(minutes, 60)
    if hours == 0:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    text = f"{hours} hour{'s' if hours != 1 else ''}"
    return text if rest == 0 else f"{text} {rest} minute{'s' if rest != 1 else ''}"


def waiting_message(pause: QuotaPaused, now: datetime | None = None) -> str:
    """What to show while embedding waits for quota. Says which limit, and when it resumes."""
    if pause.reason is None:
        return WAITING_MESSAGE
    moment = (now or datetime.now(UTC)) + timedelta(seconds=pause.retry_after)
    when = f"in about {_duration(pause.retry_after)} (around {moment:%H:%M} UTC)"
    if pause.reason == DAILY_BUCKET:
        return (
            "Paused: the free daily AI limit for search is used up. You can browse the code now; "
            f"it resumes automatically {when}."
        )
    return (
        "Waiting for the free AI quota to reset. You can browse the code now; "
        f"search will be ready automatically {when}."
    )


Publish = Callable[[JobEvent], Awaitable[None]]


async def _noop_publish(event: JobEvent) -> None:
    return None


class _Progress:
    """Writes progress to the job row first, then announces it. Only forward moves count."""

    def __init__(self, session: AsyncSession, job: IngestionJob, publish: Publish) -> None:
        self._session = session
        self._job = job
        self._publish = publish

    async def set(
        self, stage: JobStage, progress: int, chunks: tuple[int, int] | None = None
    ) -> None:
        """Move forward. `chunks` is (embedded, to embed) and counts as a change on its own."""
        progress = max(self._job.progress, min(progress, 100))
        counts_changed = chunks is not None and chunks != (
            self._job.chunks_embedded,
            self._job.chunks_to_embed,
        )
        if stage == self._job.stage and progress == self._job.progress and not counts_changed:
            return
        self._job.stage = stage
        self._job.progress = progress
        if chunks is not None:
            self._job.chunks_embedded, self._job.chunks_to_embed = chunks
        await self._session.commit()  # Committed, so GET /jobs shows the same thing.
        await self._publish(job_event(self._job))

    async def notice(self, code: str | None, message: str | None) -> None:
        """Show (or clear) a message that is not a failure, such as "waiting for quota"."""
        if self._job.error_code == code and self._job.error == message:
            return
        self._job.error_code = code
        self._job.error = message
        await self._session.commit()
        await self._publish(job_event(self._job))


async def process_job(
    session: AsyncSession,
    job_id: int,
    settings: Settings,
    publish: Publish = _noop_publish,
    registry_cache: VersionCache | None = None,
    schedule_analysis: Callable[[int], Awaitable[object]] | None = None,
    embedder: EmbeddingProvider | None = None,
    llm: LLMClient | None = None,
) -> None:
    """Run (or resume) one job. Raises QuotaPaused when embedding must wait for quota."""
    job = await session.get(IngestionJob, job_id)
    if job is None:
        logger.warning("job not found, dropping task", extra={"job_id": job_id})
        return
    if job.stage == JobStage.DONE:
        return  # Redelivered after finishing: nothing to do.
    repo = await session.get(Repository, job.repo_id)
    assert repo is not None  # Guaranteed by the foreign key.

    # A job already past parsing has a complete index (the repository is `ready`): it only
    # needs the later stages. Anything earlier starts clean, dropping partial rows.
    resuming = job.stage in (JobStage.EMBEDDING, JobStage.SUMMARIZING) and (
        repo.status == RepoStatus.READY
    )
    if resuming:
        progress = _Progress(session, job, publish)
        await progress.notice(None, None)  # No longer waiting.
    else:
        progress = await _index(
            session, job, repo, settings, publish, registry_cache, schedule_analysis
        )

    await progress.set(JobStage.EMBEDDING, max(job.progress, EMBED_START))
    await _embed(session, repo, progress, embedder, settings)
    await progress.set(JobStage.SUMMARIZING, SUMMARIZING)
    await _summarize(session, repo, llm, settings)

    job.finished_at = datetime.now(UTC)
    await progress.set(JobStage.DONE, 100)


async def _summarize(
    session: AsyncSession, repo: Repository, llm: LLMClient | None, settings: Settings
) -> None:
    """Write the overview and the architecture. A problem in either is logged and leaves that
    part missing (or plainly labelled); it must never fail an index that is otherwise
    complete, and one failing must not stop the other."""
    repo_id = repo.id  # Read now: after a rollback the row would have to be reloaded
    ref = RepoRef(repo.owner, repo.name, repo.commit_sha)
    steps: dict[str, Callable[[], Awaitable[object]]] = {
        "summary": lambda: generate_summary(session, repo_id, ref, llm, settings),
        "architecture": lambda: generate_architecture(session, repo_id, ref, llm),
    }
    for name, step in steps.items():
        try:
            await step()
        except Exception:
            logger.warning(
                "summary stage step failed", extra={"repo_id": repo_id, "step": name}, exc_info=True
            )
            try:
                await session.rollback()
            except Exception:
                logger.warning("rollback failed", extra={"repo_id": repo_id, "step": name})


async def _index(
    session: AsyncSession,
    job: IngestionJob,
    repo: Repository,
    settings: Settings,
    publish: Publish,
    registry_cache: VersionCache | None,
    schedule_analysis: Callable[[int], Awaitable[object]] | None,
) -> _Progress:
    """Download, parse and store the repository. Leaves it `ready` and browsable."""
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

    plan = await apply_embedding_policy(session, repo.id, settings)
    job.chunks_total = plan.total
    job.chunks_keyword_only = len(plan.keyword_only)
    job.chunks_capped = plan.capped
    # Vectors for text that was embedded before are copied now, while the older snapshot of this
    # repository still exists: pruning it (below) would take them away.
    reused = await reuse_embeddings(session, repo.id, settings.embed_model)
    logger.info(
        "repository indexed",
        extra={
            "job_id": job.id,
            "files": writer.files_written,
            "chunks": writer.chunks_written,
            "keyword_only": len(plan.keyword_only),
            "capped": plan.capped,
            "reused": reused,
            "edges": edges,
        },
    )
    repo.file_count = writer.files_written
    repo.status = RepoStatus.READY
    repo.indexed_at = datetime.now(UTC)
    await session.commit()
    # Browsing works from here. Moving to the embedding stage is committed with the status.
    await progress.set(JobStage.EMBEDDING, EMBED_START)

    await _housekeeping(session, repo, job.id, scan, registry_cache, schedule_analysis)
    return progress


async def _housekeeping(
    session: AsyncSession,
    repo: Repository,
    job_id: int,
    scan: ScanCollector,
    registry_cache: VersionCache | None,
    schedule_analysis: Callable[[int], Awaitable[object]] | None,
) -> None:
    """Reports and cleanup once the index is stored. A failure here must not fail the index."""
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


async def _embed(
    session: AsyncSession,
    repo: Repository,
    progress: _Progress,
    embedder: EmbeddingProvider | None,
    settings: Settings,
) -> None:
    """Embed the chunks that have no vector yet, reporting progress after every batch."""
    if embedder is None:
        logger.info("embeddings are not configured, skipping", extra={"repo_id": repo.id})
        return

    async def on_batch(embedded: int, total: int) -> None:
        fraction = embedded / total if total else 1.0
        await progress.set(
            JobStage.EMBEDDING,
            EMBED_START + int((EMBED_END - EMBED_START) * fraction),
            chunks=(embedded, total),
        )

    try:
        await embed_pending(
            session,
            repo.id,
            embedder,
            batch_size=settings.embed_batch_size,
            on_batch=on_batch,
            model=settings.embed_model,
        )
    except QuotaPaused as pause:
        # Everything embedded so far is saved. Tell the user why nothing moves for a while.
        await progress.notice(WAITING_CODE, waiting_message(pause))
        raise
    except EmbeddingStageError:
        await session.rollback()
        raise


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
    # A repository that was already parsed stays `ready`: only its search failed, and the
    # code can still be browsed (ADR-0012).
    if repo is not None and repo.status != RepoStatus.READY:
        repo.status = RepoStatus.FAILED
    await session.commit()
    await publish(JobEvent(stage="failed", progress=job.progress, error_code=code, error=job.error))
