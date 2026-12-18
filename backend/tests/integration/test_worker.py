"""The ingest task, run for real against the test database.

The task opens its own connection (it cannot join a test's rolled-back transaction),
so these tests commit rows and delete them afterwards.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.models import IngestionJob, JobStage, Repository, RepoStatus, User
from app.services import ingestion
from app.services.ingestion import RetryableError
from app.workers.celery_app import ANALYSIS_QUEUE, INGEST_QUEUE, celery_app
from app.workers.tasks import MAX_RETRIES, backoff_seconds, ingest_repo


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
            user_id=user.id, owner="o", name="n", default_branch="main", commit_sha="c" * 40
        )
        session.add(repo)
        await session.flush()
        job = IngestionJob(repo_id=repo.id)
        session.add(job)
        await session.commit()
        job_id, user_id, repo_id = job.id, user.id, repo.id
    yield job_id
    async with session_factory() as session:
        # Deleting the repository cascades to its job; the user is deleted separately.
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


async def run_in_thread(call: Callable[..., Any], *args: Any) -> Any:
    # The task calls asyncio.run, which cannot nest inside the test's event loop.
    return await asyncio.to_thread(call, *args)


async def test_task_moves_job_to_done(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run_in_thread(ingest_repo.run, committed_job)
    job, repo = await read_state(session_factory, committed_job)
    assert (job.stage, job.progress, job.error) == (JobStage.DONE, 100, None)
    assert job.started_at is not None and job.finished_at is not None
    assert repo.status == RepoStatus.READY
    assert repo.indexed_at is not None


async def test_running_a_finished_job_again_changes_nothing(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run_in_thread(ingest_repo.run, committed_job)
    first, _ = await read_state(session_factory, committed_job)
    await run_in_thread(ingest_repo.run, committed_job)  # An acks_late redelivery.
    second, _ = await read_state(session_factory, committed_job)
    assert second.finished_at == first.finished_at


async def test_unknown_job_is_dropped_quietly() -> None:
    await run_in_thread(ingest_repo.run, 987654321)


async def test_failure_marks_job_and_repo_failed(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def explode(session: AsyncSession, job_id: int) -> None:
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
    assert "parser blew up" not in (job.error or "")
    assert "ValueError" not in (job.error or "")
    assert job.finished_at is not None
    assert repo.status == RepoStatus.FAILED


async def test_transient_errors_are_retried_then_fail(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    async def flaky(session: AsyncSession, job_id: int) -> None:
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


async def test_transient_error_that_recovers_ends_done(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = ingestion.process_job
    calls = 0

    async def once_flaky(session: AsyncSession, job_id: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RetryableError("blip")
        await real(session, job_id)

    monkeypatch.setattr(ingestion, "process_job", once_flaky)
    await run_in_thread(lambda: ingest_repo.apply(args=[committed_job]))
    job, _ = await read_state(session_factory, committed_job)
    assert job.stage == JobStage.DONE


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


async def test_user_safe_errors_pass_through(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def too_big(session: AsyncSession, job_id: int) -> None:
        raise ingestion.IngestError("repo_too_large", "This repository is too large.")

    monkeypatch.setattr(ingestion, "process_job", too_big)
    await run_in_thread(ingest_repo.run, committed_job)
    job, _ = await read_state(session_factory, committed_job)
    assert (job.error_code, job.error) == ("repo_too_large", "This repository is too large.")


async def test_retrying_a_failed_job_clears_the_error(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    async with session_factory() as session:
        await ingestion.fail_job(session, committed_job, RuntimeError("x"))
    await run_in_thread(ingest_repo.run, committed_job)
    job, _ = await read_state(session_factory, committed_job)
    assert (job.stage, job.error_code, job.error) == (JobStage.DONE, None, None)
