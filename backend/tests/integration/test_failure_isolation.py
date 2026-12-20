"""A problem in an optional step must not fail an index that is otherwise complete.

The index (files, chunks, graph) is what the user needs. The reports, the cleanup, the summary
and the architecture overview come after it, and when one of them crashes the repository must
still become ready and the next step must still run.
"""

import asyncio
from pathlib import Path
from typing import Any

import pytest
import redis.asyncio as aioredis
import respx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analysis.registry import NPM_URL, PYPI_URL
from app.models import IngestionJob, JobStage, Repository, RepoStatus
from app.services import ingestion
from app.services.analysis_run import begin_run, read_run_state
from app.workers import tasks
from app.workers.tasks import analyze_repo, ingest_repo
from tests.integration.conftest import ZIP_URL
from tests.sample_repo import INDEXED_FILES, build_sample_repo, zip_sample_repo


@pytest.fixture
def sample_zip(tmp_path: Path) -> bytes:
    return zip_sample_repo(build_sample_repo(tmp_path / "repo"))


def mock_registries() -> None:
    respx.get(url__regex=rf"{NPM_URL}/.*").respond(json={"version": "1.0.0"})
    respx.get(url__regex=rf"{PYPI_URL}/.*").respond(json={"info": {"version": "1.0.0"}})


async def boom(*args: Any, **kwargs: Any) -> None:
    raise RuntimeError("this step crashed")


async def run_job(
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
@pytest.mark.parametrize(
    "step",
    ["run_complexity_report", "run_risk_report", "prune_older_snapshots", "generate_summary"],
)
async def test_a_crashing_optional_step_does_not_fail_the_index(
    monkeypatch: pytest.MonkeyPatch,
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    sample_zip: bytes,
    step: str,
) -> None:
    respx.get(ZIP_URL).respond(content=sample_zip)
    mock_registries()
    monkeypatch.setattr(ingestion, step, boom)

    job, repo = await run_job(session_factory, committed_job)

    assert (job.stage, job.progress, job.error_code) == (JobStage.DONE, 100, None)
    assert repo.status == RepoStatus.READY and repo.file_count == len(INDEXED_FILES)


@respx.mock
async def test_the_architecture_still_runs_when_the_summary_crashes(
    monkeypatch: pytest.MonkeyPatch,
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    sample_zip: bytes,
) -> None:
    """One failing step is skipped and the other is still tried."""
    respx.get(ZIP_URL).respond(content=sample_zip)
    mock_registries()
    called: list[str] = []

    async def architecture(*args: Any, **kwargs: Any) -> None:
        called.append("architecture")

    monkeypatch.setattr(ingestion, "generate_summary", boom)
    monkeypatch.setattr(ingestion, "generate_architecture", architecture)

    job, _ = await run_job(session_factory, committed_job)

    assert job.stage == JobStage.DONE
    assert called == ["architecture"]


@respx.mock
async def test_a_failure_that_cannot_be_rolled_back_is_still_survived(
    monkeypatch: pytest.MonkeyPatch,
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    sample_zip: bytes,
) -> None:
    """Even the cleanup after a crashed step can fail (a dead connection). The job still ends."""
    respx.get(ZIP_URL).respond(content=sample_zip)
    mock_registries()
    original = AsyncSession.rollback
    state = {"fail": False}

    async def crash_then_break_rollback(*args: Any, **kwargs: Any) -> None:
        state["fail"] = True
        raise RuntimeError("step crashed")

    async def rollback(self: AsyncSession) -> None:
        if state["fail"]:
            state["fail"] = False
            raise RuntimeError("connection lost")
        await original(self)

    monkeypatch.setattr(ingestion, "generate_summary", crash_then_break_rollback)
    monkeypatch.setattr(AsyncSession, "rollback", rollback)

    job, repo = await run_job(session_factory, committed_job)

    assert job.stage == JobStage.DONE and repo.status == RepoStatus.READY


async def test_an_analysis_task_that_crashes_marks_the_run_failed_and_frees_the_lock(
    monkeypatch: pytest.MonkeyPatch, redis_client: aioredis.Redis
) -> None:
    repo_id = 987654
    assert await begin_run(redis_client, repo_id) is not None
    monkeypatch.setattr(tasks, "_analyze", boom)

    await asyncio.to_thread(analyze_repo.run, repo_id)  # Must not raise: it is not retried

    state = await read_run_state(redis_client, repo_id)
    assert state is not None
    assert (state.state, state.error_code) == ("failed", "internal_error")
    assert await redis_client.exists(f"analysis:lock:{repo_id}") == 0
    await redis_client.delete(f"analysis:run:{repo_id}")


async def test_an_analysis_task_that_crashes_without_a_run_state_still_does_not_raise(
    monkeypatch: pytest.MonkeyPatch, redis_client: aioredis.Redis
) -> None:
    monkeypatch.setattr(tasks, "_analyze", boom)
    await asyncio.to_thread(analyze_repo.run, 987655)
    assert await read_run_state(redis_client, 987655) is None


def test_the_steps_patched_above_still_exist() -> None:
    """If a step is renamed, the monkeypatches above would silently patch nothing."""
    for name in (
        "run_complexity_report",
        "run_risk_report",
        "prune_older_snapshots",
        "generate_summary",
        "generate_architecture",
    ):
        assert callable(getattr(ingestion, name)), name
