"""The whole ingest task on the sample repository: real Postgres and Redis, mocked GitHub."""

import asyncio
import json
import logging
from pathlib import Path

import pytest
import redis.asyncio as aioredis
import respx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analysis.registry import NPM_URL, PYPI_URL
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
    RepoSummary,
)
from app.schemas.analysis import ComplexityReport, RiskReport
from app.services.progress import JobEvent, channel
from app.workers.tasks import ingest_repo
from tests.integration.conftest import ZIP_URL
from tests.sample_repo import (
    FAKE_AWS_KEY,
    FAKE_GITHUB_TOKEN,
    FAKE_PASSWORD,
    INDEXED_FILES,
    build_sample_repo,
    zip_sample_repo,
)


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
async def test_lines_that_no_chunk_holds_are_stored_so_files_can_be_shown_whole(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], sample_zip: bytes
) -> None:
    respx.get(ZIP_URL).respond(content=sample_zip)
    _, repo = await run_pipeline(session_factory, committed_job)
    async with session_factory() as session:
        nodes = {n.path: n for n in await session.scalars(select(FileNode)) if n.repo_id == repo.id}
    # The closing brace of a class is in no chunk, so it is kept separately.
    assert nodes["web/api.ts"].uncovered == [[18, "}"]]
    assert nodes["app/service.py"].uncovered is None  # Every line is in a chunk
    assert nodes["README.md"].uncovered is None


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


NPM_LATEST = {
    "axios": "1.7.9",
    "express": "5.1.0",
    "lodash": "4.17.21",
    "react": "19.1.0",
    "typescript": "5.7.2",
}
PYPI_LATEST = {"flask": "3.1.0", "requests": "2.32.3", "pydantic": "2.10.0"}


@respx.mock
async def test_risk_report_for_the_sample_repo(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    sample_zip: bytes,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    respx.get(ZIP_URL).respond(content=sample_zip)
    for name, version in NPM_LATEST.items():
        respx.get(f"{NPM_URL}/{name}/latest").respond(json={"version": version})
    for name, version in PYPI_LATEST.items():
        respx.get(f"{PYPI_URL}/{name}/json").respond(json={"info": {"version": version}})
    job, repo = await run_pipeline(session_factory, committed_job)
    assert job.stage == JobStage.DONE

    async with session_factory() as session:
        row = await session.scalar(
            select(Analysis).where(Analysis.repo_id == repo.id, Analysis.kind == AnalysisKind.RISK)
        )
    assert row is not None
    report = RiskReport.model_validate(row.findings)

    assert [d.name for d in report.dependencies if d.status == "outdated"] == [
        "express",
        "flask",
        "react",
    ]
    assert report.outdated_total == 3 and report.dependencies_total == 10
    assert [(f.folder, f.source_files, f.loc) for f in report.untested_folders] == [
        ("web", 6, 48),
        ("web/components", 1, 7),
    ]
    assert [(s.path, s.line, s.type) for s in report.secrets] == [
        ("app/settings_dev.py", 3, "aws_access_key"),
        ("app/settings_dev.py", 4, "github_token"),
        ("app/settings_dev.py", 6, "generic_secret"),
    ]
    # Locations only: the values are in neither the stored findings nor the logs.
    stored = json.dumps(row.findings)
    for value in (FAKE_AWS_KEY, FAKE_GITHUB_TOKEN, FAKE_PASSWORD):
        assert value not in stored and value not in caplog.text


SUMMARY_TEXT = "A small shop with a Python order service and a TypeScript client, as a demo."


def fake_model(monkeypatch: pytest.MonkeyPatch, behaviour: object) -> object:
    """Make the worker's model client a fake, as `LLM_MODEL` would in production."""
    from app.core.config import get_settings
    from app.services.llm import LLMClient
    from app.workers import tasks
    from tests.fake_llm import FakeCompleter

    completer = FakeCompleter({"gemini/fake": behaviour})
    settings = get_settings().model_copy(update={"llm_model": "gemini/fake", "llm_fallback": ""})
    monkeypatch.setattr(
        tasks, "_llm", lambda redis: LLMClient(settings=settings, completer=completer)
    )
    return completer


async def summary_of(
    session_factory: async_sessionmaker[AsyncSession], repo_id: int
) -> RepoSummary:
    async with session_factory() as session:
        row = await session.get(RepoSummary, repo_id)
        assert row is not None
        return row


@respx.mock
async def test_the_summarizing_stage_stores_the_overview_and_the_facts(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    sample_zip: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.fake_llm import response

    fake_model(monkeypatch, response(SUMMARY_TEXT))
    respx.get(ZIP_URL).respond(content=sample_zip)
    job, repo = await run_pipeline(session_factory, committed_job)
    assert job.stage == JobStage.DONE
    row = await summary_of(session_factory, repo.id)
    assert row.summary == SUMMARY_TEXT
    assert [f["name"] for f in row.stack["frameworks"]] == ["React", "Express", "Django", "Flask"]  # type: ignore[index]
    assert row.run_steps[0] == {  # type: ignore[index]
        "label": "Install",
        "command": "npm install",
        "source": "package.json",
    }


@respx.mock
async def test_a_failing_model_never_fails_the_index(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    sample_zip: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.fake_llm import unavailable_error

    fake_model(monkeypatch, unavailable_error("gemini/fake"))
    respx.get(ZIP_URL).respond(content=sample_zip)
    job, repo = await run_pipeline(session_factory, committed_job)
    assert (job.stage, job.progress, job.error_code) == (JobStage.DONE, 100, None)
    assert repo.status == RepoStatus.READY
    row = await summary_of(session_factory, repo.id)
    assert row.summary == "" and row.stack["frameworks"] and row.run_steps  # type: ignore[index]


@respx.mock
async def test_without_a_model_the_facts_are_still_stored(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], sample_zip: bytes
) -> None:
    respx.get(ZIP_URL).respond(content=sample_zip)  # LLM_MODEL is blank in tests
    job, repo = await run_pipeline(session_factory, committed_job)
    assert job.stage == JobStage.DONE
    row = await summary_of(session_factory, repo.id)
    assert row.summary == "" and row.run_steps


@respx.mock
async def test_running_the_job_again_leaves_one_summary_row(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    sample_zip: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import func

    from tests.fake_llm import response

    fake_model(monkeypatch, response(SUMMARY_TEXT))
    respx.get(ZIP_URL).respond(content=sample_zip)
    _, repo = await run_pipeline(session_factory, committed_job)
    async with session_factory() as session:
        job = await session.get(IngestionJob, committed_job)
        assert job is not None
        job.stage, job.progress = JobStage.SUMMARIZING, 95  # A redelivered, interrupted job
        await session.commit()
    await run_pipeline(session_factory, committed_job)
    async with session_factory() as session:
        count = await session.scalar(
            select(func.count()).select_from(RepoSummary).where(RepoSummary.repo_id == repo.id)
        )
    assert count == 1


@respx.mock
async def test_the_pipeline_stores_model_labelled_architecture_next_to_the_summary(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    sample_zip: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import get_settings
    from app.schemas.architecture import Architecture
    from app.services.llm import LLMClient
    from app.workers import tasks
    from tests.fake_llm import RepoCompleter

    completer = RepoCompleter(SUMMARY_TEXT)
    settings = get_settings().model_copy(update={"llm_model": "gemini/fake", "llm_fallback": ""})
    monkeypatch.setattr(
        tasks, "_llm", lambda redis: LLMClient(settings=settings, completer=completer)
    )
    respx.get(ZIP_URL).respond(content=sample_zip)
    job, repo = await run_pipeline(session_factory, committed_job)
    assert job.stage == JobStage.DONE
    row = await summary_of(session_factory, repo.id)
    assert row.summary == SUMMARY_TEXT and row.architecture is not None
    architecture = Architecture.model_validate(row.architecture)
    assert architecture.source == "model" and architecture.groups
    assert all(g.label == f"Label {g.path}" for g in architecture.groups)


@respx.mock
async def test_without_a_model_the_pipeline_stores_plain_architecture(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], sample_zip: bytes
) -> None:
    from app.schemas.architecture import Architecture

    respx.get(ZIP_URL).respond(content=sample_zip)
    job, repo = await run_pipeline(session_factory, committed_job)
    assert job.stage == JobStage.DONE
    row = await summary_of(session_factory, repo.id)
    architecture = Architecture.model_validate(row.architecture)
    assert architecture.source == "deterministic" and architecture.groups
    assert row.summary == ""  # The overview stays missing; the diagram does not


@respx.mock
async def test_a_model_that_only_writes_prose_still_gives_a_plain_diagram(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    sample_zip: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.fake_llm import response

    fake_model(monkeypatch, response(SUMMARY_TEXT))  # Same prose for every prompt
    respx.get(ZIP_URL).respond(content=sample_zip)
    job, repo = await run_pipeline(session_factory, committed_job)
    assert job.stage == JobStage.DONE
    row = await summary_of(session_factory, repo.id)
    assert row.summary == SUMMARY_TEXT
    assert row.architecture is not None and row.architecture["source"] == "deterministic"
