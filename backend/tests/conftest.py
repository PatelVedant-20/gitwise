"""Database fixtures.

Tests run against a separate database (TEST_DATABASE_URL, default gitwise_test).
It is created and migrated on first use and kept afterwards to make reruns fast.
Every test runs in a transaction that is rolled back, so no rows stay behind.
If a migration that was already applied is edited or removed, drop the test
database and it will be rebuilt.
"""

import asyncio
import os
from collections.abc import AsyncIterator, Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
import redis.asyncio as aioredis
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.api.deps import get_session_maker
from app.core.config import get_settings
from app.db.seed import fake_embedding
from app.db.session import get_db
from app.main import create_app
from app.models import FileNode, Repository, User
from app.services.github import GitHubClient, build_http_client
from app.services.llm import LLMClient
from tests.fake_embeddings import FakeEmbeddingProvider
from tests.fake_llm import FakeCompleter

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL", "postgresql+asyncpg://gitwise:gitwise@localhost:5433/gitwise_test"
)
# Redis database 15 is only for tests and is flushed around every test that uses it.
TEST_REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:6379/15")
ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def run_sync(coroutine: Coroutine[Any, Any, Any]) -> Any:
    """Run a coroutine on its own thread, away from pytest-asyncio's event loop."""
    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, coroutine).result()


def alembic_config(url: str) -> Config:
    config = Config(str(ALEMBIC_INI), attributes={"configure_logger": False})
    # configparser treats % as interpolation, and URL-encoded passwords contain it.
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def migrate(url: str, action: Callable[[Config, str], None], revision: str) -> None:
    # env.py calls asyncio.run, so this must not run inside an event loop.
    with ThreadPoolExecutor(max_workers=1) as executor:
        executor.submit(action, alembic_config(url), revision).result()


async def admin_execute(statement: str, **params: Any) -> Any:
    """Run one statement outside a transaction on the server's "postgres" database."""
    url = make_url(TEST_DATABASE_URL).set(database="postgres")
    engine = create_async_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    async with engine.connect() as connection:
        result = await connection.execute(text(statement), params)
        value = result.scalar() if result.returns_rows else None
    await engine.dispose()
    return value


@pytest.fixture(scope="session")
def test_database_url() -> str:
    name = make_url(TEST_DATABASE_URL).database
    # Guards against pointing the tests at a development or production database.
    assert name and name.endswith("_test"), f"test database name must end in _test: {name}"
    exists = run_sync(admin_execute("SELECT 1 FROM pg_database WHERE datname = :n", n=name))
    if not exists:
        run_sync(admin_execute(f'CREATE DATABASE "{name}"'))
    migrate(TEST_DATABASE_URL, command.upgrade, "head")
    return TEST_DATABASE_URL


@pytest.fixture
async def db_session(test_database_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(test_database_url, poolclass=NullPool)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        # A commit inside a test releases a savepoint; the outer transaction
        # stays open and is rolled back below.
        async with AsyncSession(
            bind=connection,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        ) as session:
            yield session
        await transaction.rollback()
    await engine.dispose()


@pytest.fixture
def fake_embedder() -> Callable[[str], list[float]]:
    return fake_embedding


@pytest.fixture
def fake_embedding_provider() -> FakeEmbeddingProvider:
    """An embedding provider that never touches the network (hash of the text to a vector)."""
    return FakeEmbeddingProvider()


@pytest.fixture
def fake_llm() -> Callable[..., tuple[LLMClient, FakeCompleter]]:
    """Builds a model client over scripted behaviour per model name. No network.

    `fake_llm({"gemini/x": chunks_or_response, "groq/y": ...})` returns the client and the
    completer that records every call. The first name is the primary, the second the fallback.
    """

    def build(behaviours: dict[str, Any]) -> tuple[LLMClient, FakeCompleter]:
        names = list(behaviours)
        settings = get_settings().model_copy(
            update={"llm_model": names[0], "llm_fallback": names[1] if len(names) > 1 else ""}
        )
        completer = FakeCompleter(behaviours)
        return LLMClient(settings=settings, completer=completer), completer

    return build


@pytest.fixture
async def user(db_session: AsyncSession) -> User:
    user = User(github_id=1, login="octocat")
    db_session.add(user)
    await db_session.flush()
    return user


@pytest.fixture
async def repo(db_session: AsyncSession, user: User) -> Repository:
    repo = Repository(
        user_id=user.id,
        owner="octocat",
        name="hello",
        default_branch="main",
        commit_sha="a" * 40,
    )
    db_session.add(repo)
    await db_session.flush()
    return repo


@pytest.fixture
async def file_node(db_session: AsyncSession, repo: Repository) -> FileNode:
    node = FileNode(repo_id=repo.id, path="app/main.py")
    db_session.add(node)
    await db_session.flush()
    return node


@pytest.fixture
async def redis_client() -> AsyncIterator[aioredis.Redis]:
    client = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


@pytest.fixture
async def app(db_session: AsyncSession, redis_client: aioredis.Redis) -> FastAPI:
    """The real app, wired to the test transaction and the test Redis database."""
    app = create_app()
    # ASGITransport does not run the lifespan, so attach the client by hand.
    app.state.redis = redis_client
    # Real client; respx intercepts its requests. No test reaches the network.
    app.state.github = GitHubClient(build_http_client(get_settings()))

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    @asynccontextmanager
    async def shared_session() -> AsyncIterator[AsyncSession]:
        yield db_session  # Streams read through the test transaction, and must not close it.

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_session_maker] = lambda: shared_session
    return app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    # raise_app_exceptions=False: let the 500 handler answer instead of re-raising.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
def enqueued(app: FastAPI) -> list[int]:
    """Replaces the Celery publisher; collects the job ids that would have been queued."""
    from app.api.deps import get_enqueue_ingest

    job_ids: list[int] = []

    async def record(job_id: int) -> None:
        job_ids.append(job_id)

    app.dependency_overrides[get_enqueue_ingest] = lambda: record
    return job_ids
