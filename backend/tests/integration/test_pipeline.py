"""The whole ingest task on the sample repository: real Postgres and Redis, mocked GitHub."""

import asyncio
from pathlib import Path

import pytest
import redis.asyncio as aioredis
import respx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import (
    Analysis,
    AnalysisKind,
    CodeChunk,
    DependencyEdge,
    FileNode,
    IngestionJob,
    JobStage,
    Repository,
    RepoStatus,
)
from app.schemas.analysis import ComplexityReport
from app.services.progress import JobEvent, channel
from app.workers.tasks import ingest_repo
from tests.integration.conftest import ZIP_URL
from tests.sample_repo import INDEXED_FILES, build_sample_repo, zip_sample_repo


@pytest.fixture
def sample_zip(tmp_path: Path) -> bytes:
    return zip_sample_repo(build_sample_repo(tmp_path / "repo"))


async def run_pipeline(
    session_factory: async_sessionmaker[AsyncSession], job_id: int
) -> tuple[IngestionJob, Repository]:
    await asyncio.to_thread(ingest_repo.run, job_id)
    async with session_factory() as session:
        job = await session.get(IngestionJob, job_id)
        assert job is not None
        repo = await session.get(Repository, job.repo_id)
        assert repo is not None
        return job, repo


@respx.mock
async def test_sample_repo_is_indexed_end_to_end(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    sample_zip: bytes,
    tmp_path: Path,
    temp_dirs: list[Path],
) -> None:
    respx.get(ZIP_URL).respond(content=sample_zip)
    job, repo = await run_pipeline(session_factory, committed_job)

    assert (job.stage, job.progress, job.error_code) == (JobStage.DONE, 100, None)
    assert repo.status == RepoStatus.READY and repo.file_count == len(INDEXED_FILES)
    assert all(not path.exists() for path in temp_dirs)

    async with session_factory() as session:
        nodes = {n.path: n for n in await session.scalars(select(FileNode))}
        nodes = {p: n for p, n in nodes.items() if n.repo_id == repo.id}
        chunks = [c for c in await session.scalars(select(CodeChunk)) if c.repo_id == repo.id]
        edges = list(await session.scalars(select(DependencyEdge)))
    by_id = {n.id: n.path for n in nodes.values()}

    # Files, languages and line counts.
    assert sorted(nodes) == sorted(INDEXED_FILES)
    assert nodes["app/service.py"].language == "python" and nodes["app/service.py"].loc == 64
    assert nodes["web/api.ts"].language == "typescript"
    assert nodes["web/components/Button.tsx"].language == "typescript"
    assert nodes["README.md"].language == "markdown"
    assert nodes["app/tables.py"].loc == 525
    assert nodes["app/__init__.py"].loc == 0

    # Every stored chunk slices back to the original file by its line range.
    disk = tmp_path / "repo"
    assert len(chunks) > 100
    for chunk in chunks:
        original = (disk / chunk.path).read_text(encoding="utf-8").replace("\r\n", "\n")
        lines = original.split("\n")
        assert chunk.content == "\n".join(lines[chunk.start_line - 1 : chunk.end_line])
        assert chunk.embedding is None  # Embeddings arrive in Phase 6.

    process = next(c for c in chunks if c.symbol == "process")
    assert (process.path, process.kind, process.start_line, process.end_line) == (
        "app/service.py",
        "function",
        7,
        41,
    )

    # Dependency edges, including both cycles and an unresolved import that is skipped.
    internal = {(by_id[e.source_id], by_id[e.target_id]) for e in edges if e.target_id}
    external = {(by_id[e.source_id], e.external_pkg) for e in edges if e.external_pkg}
    assert ("app/service.py", "app/models.py") in internal
    assert ("app/models.py", "app/service.py") in internal
    assert ("web/a.ts", "web/b.ts") in internal and ("web/b.ts", "web/a.ts") in internal
    assert ("web/index.ts", "web/api.ts") in internal
    assert not any(target == "web/not-there.ts" for _, target in internal)
    assert ("app/utils.py", "requests") in external
    assert ("web/api.ts", "axios") in external
    assert len(edges) == len(internal) + len(external)


@respx.mock
async def test_noise_never_reaches_the_database(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], sample_zip: bytes
) -> None:
    respx.get(ZIP_URL).respond(content=sample_zip)
    await run_pipeline(session_factory, committed_job)
    async with session_factory() as session:
        paths = set(await session.scalars(select(FileNode.path)))
    assert not {p for p in paths if "node_modules" in p or p.startswith("dist/")}
    assert "package-lock.json" not in paths and "static/logo.png" not in paths


@respx.mock
async def test_progress_events_for_the_sample_repo_are_ordered(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    redis_client: aioredis.Redis,
    sample_zip: bytes,
) -> None:
    respx.get(ZIP_URL).respond(content=sample_zip)
    pubsub = redis_client.pubsub()
    await pubsub.subscribe(channel(committed_job))
    await run_pipeline(session_factory, committed_job)

    events: list[JobEvent] = []
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline:
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.5)
        if message is not None:
            events.append(JobEvent.from_json(message["data"]))
            if events[-1].is_final:
                break
    await pubsub.aclose()

    progress = [e.progress for e in events]
    assert progress == sorted(progress) and events[-1].stage == "done"
    assert {"downloading", "parsing", "embedding", "summarizing", "done"} <= {
        e.stage for e in events
    }


@respx.mock
async def test_complexity_is_measured_and_reported(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], sample_zip: bytes
) -> None:
    respx.get(ZIP_URL).respond(content=sample_zip)
    job, repo = await run_pipeline(session_factory, committed_job)

    async with session_factory() as session:
        nodes = {n.path: n for n in await session.scalars(select(FileNode)) if n.repo_id == repo.id}
        row = await session.scalar(
            select(Analysis).where(
                Analysis.repo_id == repo.id, Analysis.kind == AnalysisKind.COMPLEXITY
            )
        )
    assert nodes["app/service.py"].complexity == 23
    assert nodes["app/utils.py"].complexity == 1
    assert nodes["app/__init__.py"].complexity == 0  # Measured, no functions
    assert nodes["README.md"].complexity is None  # Not a language we measure
    assert nodes["web/api.ts"].complexity == 1

    assert row is not None
    report = ComplexityReport.model_validate(row.findings)
    assert [(f.path, f.max_ccn, f.reasons) for f in report.flagged] == [
        ("app/service.py", 23, ["complex_function"]),
        ("app/tables.py", 1, ["large_file"]),
    ]
    assert report.files_total == len(INDEXED_FILES) and report.max_ccn == 23
