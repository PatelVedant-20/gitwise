"""The ingest task, run for real against the test database and Redis.

The task opens its own connection (it cannot join a test's rolled-back transaction),
so these tests commit rows and delete them afterwards. Only GitHub is mocked.
"""

import asyncio
import io
import logging
import zipfile
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import redis.asyncio as aioredis
import respx
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.models import (
    CodeChunk,
    DependencyEdge,
    FileNode,
    IngestionJob,
    JobStage,
    Repository,
    RepoStatus,
    User,
    UserRepo,
)
from app.services import ingestion
from app.services.ingestion import RetryableError
from app.services.progress import JobEvent, channel
from app.workers.celery_app import ANALYSIS_QUEUE, INGEST_QUEUE, celery_app
from app.workers.tasks import MAX_RETRIES, backoff_seconds, ingest_repo

SHA = "c" * 40
ZIP_URL = f"https://api.github.com/repos/o/n/zipball/{SHA}"

PROJECT = {
    "o-n-ccc/app/__init__.py": "",
    "o-n-ccc/app/a.py": "from app import b\nimport requests\n\n\ndef fa():\n    return b.fb()\n",
    "o-n-ccc/app/b.py": (
        "from app import a\n\n\ndef fb():\n    return 1\n\n\n"
        "class B:\n    def m(self):\n        return a.fa\n"
    ),
    "o-n-ccc/web/index.ts": "import { x } from './x';\nexport function main() { return x; }\n",
    "o-n-ccc/web/x.ts": "export const x = 1;\n",
    "o-n-ccc/README.md": "# Demo\n\nHello.\n",
    "o-n-ccc/node_modules/dep/index.js": "module.exports = 1;\n",
    "o-n-ccc/logo.png": "\x89PNG\x00\x00",
}


def zip_bytes(entries: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in entries.items():
            archive.writestr(name, text.encode("latin-1", errors="replace"))
    return buffer.getvalue()


@pytest.fixture
async def session_factory(
    test_database_url: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def committed_job(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[int]:
    async with session_factory() as session:
        user = User(github_id=990001, login="worker-test")
        session.add(user)
        await session.flush()
        repo = Repository(
            user_id=user.id, owner="o", name="n", default_branch="main", commit_sha=SHA
        )
        session.add(repo)
        await session.flush()
        session.add(UserRepo(user_id=user.id, repo_id=repo.id))
        job = IngestionJob(repo_id=repo.id)
        session.add(job)
        await session.commit()
        job_id, user_id, repo_id = job.id, user.id, repo.id
    yield job_id
    async with session_factory() as session:
        # Deleting the repository cascades to its job, files, chunks and edges.
        await session.execute(delete(Repository).where(Repository.id == repo_id))
        await session.execute(delete(User).where(User.id == user_id))
        await session.commit()


async def read_state(
    factory: async_sessionmaker[AsyncSession], job_id: int
) -> tuple[IngestionJob, Repository]:
    async with factory() as session:
        job = await session.get(IngestionJob, job_id)
        assert job is not None
        repo = await session.get(Repository, job.repo_id)
        assert repo is not None
        return job, repo


async def counts(factory: async_sessionmaker[AsyncSession], repo_id: int) -> dict[str, int]:
    async with factory() as session:
        return {
            "files": await session.scalar(
                select(func.count()).select_from(FileNode).where(FileNode.repo_id == repo_id)
            )
            or 0,
            "chunks": await session.scalar(
                select(func.count()).select_from(CodeChunk).where(CodeChunk.repo_id == repo_id)
            )
            or 0,
            "edges": await session.scalar(
                select(func.count())
                .select_from(DependencyEdge)
                .join(FileNode, FileNode.id == DependencyEdge.source_id)
                .where(FileNode.repo_id == repo_id)
            )
            or 0,
        }


async def run_in_thread(call: Callable[..., Any], *args: Any) -> Any:
    # The task calls asyncio.run, which cannot nest inside the test's event loop.
    return await asyncio.to_thread(call, *args)


async def collect_events(pubsub: aioredis.client.PubSub) -> list[JobEvent]:
    """Read events until a final one arrives. (The first read swallows the subscribe ack.)"""
    events: list[JobEvent] = []
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline:
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.5)
        if message is None:
            continue
        events.append(JobEvent.from_json(message["data"]))
        if events[-1].is_final:
            break
    return events


@pytest.fixture
def temp_dirs(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Records every temp folder the download service creates."""
    import tempfile

    import app.services.download as download

    created: list[Path] = []
    real = tempfile.mkdtemp

    def spy(*args: Any, **kwargs: Any) -> str:
        path: str = real(*args, **kwargs)
        created.append(Path(path))
        return path

    monkeypatch.setattr(download.tempfile, "mkdtemp", spy)
    return created


# ---- the pipeline ----------------------------------------------------------------------


@respx.mock
async def test_task_indexes_the_repository(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], temp_dirs: list[Path]
) -> None:
    respx.get(ZIP_URL).respond(content=zip_bytes(PROJECT))
    await run_in_thread(ingest_repo.run, committed_job)

    job, repo = await read_state(session_factory, committed_job)
    assert (job.stage, job.progress, job.error, job.error_code) == (JobStage.DONE, 100, None, None)
    assert job.started_at is not None and job.finished_at is not None
    assert repo.status == RepoStatus.READY and repo.indexed_at is not None

    async with session_factory() as session:
        files = {
            f.path: f
            for f in (await session.scalars(select(FileNode))).all()
            if f.repo_id == repo.id
        }
    # Ignored folders, binaries and the zip's top folder never reach the database.
    assert set(files) == {
        "app/__init__.py",
        "app/a.py",
        "app/b.py",
        "web/index.ts",
        "web/x.ts",
        "README.md",
    }
    assert files["app/a.py"].language == "python"
    assert files["app/a.py"].loc == 6
    assert files["web/index.ts"].language == "typescript"
    assert repo.file_count == 6

    found = await counts(session_factory, repo.id)
    assert found["chunks"] >= 8
    assert found["edges"] >= 5  # a<->b, a->requests, index->x, ...
    assert all(not path.exists() for path in temp_dirs) and len(temp_dirs) == 1


@respx.mock
async def test_progress_events_arrive_in_order(
    committed_job: int, redis_client: aioredis.Redis
) -> None:
    respx.get(ZIP_URL).respond(content=zip_bytes(PROJECT))
    pubsub = redis_client.pubsub()
    await pubsub.subscribe(channel(committed_job))
    await run_in_thread(ingest_repo.run, committed_job)
    events = await collect_events(pubsub)
    await pubsub.aclose()

    stages = [e.stage for e in events]
    assert stages[0] == "downloading" and stages[-1] == "done"
    order = ["downloading", "parsing", "embedding", "summarizing", "done"]
    assert [s for s in order if s in stages] == order
    assert stages == sorted(stages, key=order.index)  # never goes backwards
    progress = [e.progress for e in events]
    assert progress == sorted(progress) and len(set(progress)) == len(progress)
    assert events[-1].progress == 100 and all(e.error is None for e in events)


@respx.mock
async def test_rerunning_after_a_failure_leaves_no_duplicates(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    respx.get(ZIP_URL).respond(content=zip_bytes(PROJECT))
    await run_in_thread(ingest_repo.run, committed_job)
    job, repo = await read_state(session_factory, committed_job)
    first = await counts(session_factory, repo.id)

    # A half-finished earlier attempt, as after a crash: the job is not done.
    async with session_factory() as session:
        stored = await session.get(IngestionJob, committed_job)
        assert stored is not None
        stored.stage, stored.progress = JobStage.PARSING, 40
        await session.commit()

    await run_in_thread(ingest_repo.run, committed_job)
    assert await counts(session_factory, repo.id) == first
    job, _ = await read_state(session_factory, committed_job)
    assert job.stage == JobStage.DONE


@respx.mock
async def test_a_finished_job_is_not_run_again(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    route = respx.get(ZIP_URL).respond(content=zip_bytes(PROJECT))
    await run_in_thread(ingest_repo.run, committed_job)
    first, _ = await read_state(session_factory, committed_job)
    await run_in_thread(ingest_repo.run, committed_job)  # An acks_late redelivery.
    second, _ = await read_state(session_factory, committed_job)
    assert second.finished_at == first.finished_at
    assert route.call_count == 1


@respx.mock
async def test_one_unparseable_file_does_not_fail_the_run(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = ingestion.chunk_file

    def flaky(path: str, text: str, tree: Any = None) -> Any:
        if path == "app/b.py":
            raise RuntimeError("grammar bug")
        return real(path, text, tree)

    monkeypatch.setattr(ingestion, "chunk_file", flaky)
    respx.get(ZIP_URL).respond(content=zip_bytes(PROJECT))
    await run_in_thread(ingest_repo.run, committed_job)
    job, repo = await read_state(session_factory, committed_job)
    assert job.stage == JobStage.DONE
    async with session_factory() as session:
        chunk = await session.scalar(select(CodeChunk).where(CodeChunk.path == "app/b.py"))
    assert chunk is not None and chunk.kind == "window"  # still searchable


# ---- failures --------------------------------------------------------------------------


@respx.mock
async def test_missing_archive_fails_with_a_safe_error_and_an_event(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    redis_client: aioredis.Redis,
    temp_dirs: list[Path],
) -> None:
    respx.get(ZIP_URL).respond(404)
    pubsub = redis_client.pubsub()
    await pubsub.subscribe(channel(committed_job))
    await run_in_thread(ingest_repo.run, committed_job)
    events = await collect_events(pubsub)
    await pubsub.aclose()

    job, repo = await read_state(session_factory, committed_job)
    assert (job.stage, job.error_code) == (JobStage.FAILED, "repo_not_found")
    assert repo.status == RepoStatus.FAILED
    assert events[-1].stage == "failed" and events[-1].error_code == "repo_not_found"
    assert all(not path.exists() for path in temp_dirs)


@respx.mock
async def test_temp_folder_is_removed_when_parsing_blows_up(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    temp_dirs: list[Path],
) -> None:
    def explode(*args: Any, **kwargs: Any) -> Any:
        raise MemoryError("simulated")

    monkeypatch.setattr(ingestion, "iter_source_files", explode)
    respx.get(ZIP_URL).respond(content=zip_bytes(PROJECT))
    await run_in_thread(ingest_repo.run, committed_job)
    assert len(temp_dirs) == 1 and not temp_dirs[0].exists()
    job, _ = await read_state(session_factory, committed_job)
    assert (job.stage, job.error_code) == (JobStage.FAILED, "internal_error")


@respx.mock
async def test_a_hostile_archive_fails_cleanly(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], temp_dirs: list[Path]
) -> None:
    hostile = {"o-n-ccc/ok.py": "x = 1\n", "x/../../evil": "y"}
    respx.get(ZIP_URL).respond(content=zip_bytes(hostile))
    await run_in_thread(ingest_repo.run, committed_job)
    job, _ = await read_state(session_factory, committed_job)
    assert (job.stage, job.error_code) == (JobStage.FAILED, "archive_unsafe")
    assert all(not path.exists() for path in temp_dirs)


async def test_unknown_job_is_dropped_quietly() -> None:
    await run_in_thread(ingest_repo.run, 987654321)


async def test_failure_marks_job_and_repo_failed(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def explode(*args: Any, **kwargs: Any) -> None:
        raise ValueError("parser blew up")

    monkeypatch.setattr(ingestion, "process_job", explode)
    with caplog.at_level(logging.ERROR, logger="app.ingestion"):
        await run_in_thread(ingest_repo.run, committed_job)
    # The full exception is logged with the job id.
    record = next(r for r in caplog.records if r.message == "ingest failed")
    assert record.job_id == committed_job  # type: ignore[attr-defined]
    assert record.exc_info is not None and "parser blew up" in str(record.exc_info[1])

    job, repo = await read_state(session_factory, committed_job)
    assert job.stage == JobStage.FAILED
    assert job.error_code == "internal_error"
    assert "parser blew up" not in (job.error or "") and "ValueError" not in (job.error or "")
    assert job.finished_at is not None
    assert repo.status == RepoStatus.FAILED


async def test_transient_errors_are_retried_then_fail(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    async def flaky(*args: Any, **kwargs: Any) -> None:
        nonlocal attempts
        attempts += 1
        raise RetryableError("rate limited")

    monkeypatch.setattr(ingestion, "process_job", flaky)
    # apply() runs the task eagerly, including its retries.
    await run_in_thread(lambda: ingest_repo.apply(args=[committed_job]))
    assert attempts == MAX_RETRIES + 1
    job, _ = await read_state(session_factory, committed_job)
    assert job.stage == JobStage.FAILED
    assert job.error_code == "temporarily_unavailable"
    assert "rate limited" not in (job.error or "")


@respx.mock
async def test_transient_error_that_recovers_ends_done(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    respx.get(ZIP_URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, content=zip_bytes(PROJECT))]
    )
    await run_in_thread(lambda: ingest_repo.apply(args=[committed_job]))
    job, _ = await read_state(session_factory, committed_job)
    assert job.stage == JobStage.DONE


async def test_user_safe_errors_pass_through(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def too_big(*args: Any, **kwargs: Any) -> None:
        raise ingestion.IngestError("repo_too_large", "This repository is too large.")

    monkeypatch.setattr(ingestion, "process_job", too_big)
    await run_in_thread(ingest_repo.run, committed_job)
    job, _ = await read_state(session_factory, committed_job)
    assert (job.error_code, job.error) == ("repo_too_large", "This repository is too large.")


@respx.mock
async def test_retrying_a_failed_job_clears_the_error(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    async with session_factory() as session:
        await ingestion.fail_job(session, committed_job, RuntimeError("x"))
    respx.get(ZIP_URL).respond(content=zip_bytes(PROJECT))
    await run_in_thread(ingest_repo.run, committed_job)
    job, repo = await read_state(session_factory, committed_job)
    assert (job.stage, job.error_code, job.error) == (JobStage.DONE, None, None)
    assert repo.status == RepoStatus.READY


def test_celery_is_configured_for_safe_redelivery() -> None:
    conf = celery_app.conf
    assert conf.task_acks_late is True
    assert conf.worker_prefetch_multiplier == 1
    assert conf.task_serializer == "json"
    assert list(conf.accept_content) == ["json"]
    assert set(conf.task_queues) == {INGEST_QUEUE, ANALYSIS_QUEUE}
    assert conf.task_routes["ingest_repo"] == {"queue": INGEST_QUEUE}


def test_backoff_grows_and_is_capped() -> None:
    assert 3 <= backoff_seconds(0) <= 7
    assert 7 <= backoff_seconds(1) <= 13
    assert backoff_seconds(20) <= 375


@respx.mock
async def test_finishing_an_index_prunes_the_older_snapshot_and_keeps_the_links(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    _, new_repo = await read_state(session_factory, committed_job)
    async with session_factory() as session:
        link = await session.scalar(select(UserRepo).where(UserRepo.repo_id == new_repo.id))
        assert link is not None
        old = Repository(
            owner="o",
            name="n",
            default_branch="main",
            commit_sha="d" * 40,
            status=RepoStatus.READY,
        )
        session.add(old)
        await session.flush()
        session.add(UserRepo(user_id=link.user_id, repo_id=old.id))
        await session.commit()
        old_id, user_id = old.id, link.user_id

    respx.get(ZIP_URL).respond(content=zip_bytes(PROJECT))
    await run_in_thread(ingest_repo.run, committed_job)

    async with session_factory() as session:
        assert await session.get(Repository, old_id) is None
        links = (
            await session.scalars(select(UserRepo.repo_id).where(UserRepo.user_id == user_id))
        ).all()
        assert list(links) == [new_repo.id]
