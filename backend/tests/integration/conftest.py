"""Fixtures for tests that run the ingest task against the test database."""

import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.models import IngestionJob, Repository, User, UserRepo

SHA = "c" * 40
ZIP_URL = f"https://api.github.com/repos/o/n/zipball/{SHA}"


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


@pytest.fixture
def temp_dirs(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Records every temp folder the download service creates."""
    import app.services.download as download

    created: list[Path] = []
    real = tempfile.mkdtemp

    def spy(*args: Any, **kwargs: Any) -> str:
        path: str = real(*args, **kwargs)
        created.append(Path(path))
        return path

    monkeypatch.setattr(download.tempfile, "mkdtemp", spy)
    return created


@pytest.fixture(autouse=True)
def analysis_queue(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Collects the repo ids the ingest task schedules analyses for, instead of publishing.

    Autouse: no test in this folder may put a message on the real broker.
    """
    repo_ids: list[int] = []

    async def record(repo_id: int) -> None:
        repo_ids.append(repo_id)

    monkeypatch.setattr("app.workers.tasks.enqueue_analysis", record)
    return repo_ids
