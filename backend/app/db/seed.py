"""Insert one fake, fully indexed repository for local development.

Run with `uv run python -m app.db.seed`. Running it again replaces the data.
"""

import asyncio
import hashlib
import math
import random

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import async_session_factory, engine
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
    User,
    UserRepo,
)
from app.models.code_chunk import EMBEDDING_DIM

# Real GitHub ids are positive, so the seed user can never collide with one.
SEED_GITHUB_ID = -1
SEED_OWNER = "example"
SEED_NAME = "sample"
SEED_SHA = "0" * 40
LINES_PER_CHUNK = 10

# path -> the functions it defines; each function becomes one chunk.
SEED_FILES = {
    "app/main.py": ["create_app", "register_routes", "health", "startup", "shutdown"],
    "app/auth.py": ["login", "logout", "hash_password", "verify_password", "current_user"],
    "app/db.py": ["connect", "disconnect", "get_session", "run_query", "migrate"],
    "app/users.py": ["create_user", "get_user", "update_user", "delete_user", "list_users"],
    "app/config.py": ["load_config", "get_env", "parse_bool", "parse_int", "validate"],
    "app/utils.py": ["slugify", "chunked", "retry", "now_utc", "format_size"],
}
# (source path, target path)
SEED_INTERNAL_EDGES = [
    ("app/main.py", "app/auth.py"),
    ("app/main.py", "app/config.py"),
    ("app/auth.py", "app/users.py"),
    ("app/users.py", "app/db.py"),
    ("app/db.py", "app/config.py"),
]
# (source path, package)
SEED_EXTERNAL_EDGES = [
    ("app/main.py", "fastapi"),
    ("app/db.py", "sqlalchemy"),
    ("app/auth.py", "bcrypt"),
]


def fake_embedding(text: str) -> list[float]:
    """Return a unit vector that depends only on the text.

    It carries no meaning: similar texts do not get similar vectors.
    """
    rng = random.Random(hashlib.sha256(text.encode()).digest())
    vector = [rng.gauss(0.0, 1.0) for _ in range(EMBEDDING_DIM)]
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector]


async def seed(session: AsyncSession) -> dict[str, int]:
    """Replace the seed dataset and return the number of rows inserted per table."""
    # Deleting the repository cascades to everything that belongs to it.
    await session.execute(
        delete(Repository).where(
            Repository.owner == SEED_OWNER,
            Repository.name == SEED_NAME,
            Repository.commit_sha == SEED_SHA,
        )
    )
    await session.execute(delete(User).where(User.github_id == SEED_GITHUB_ID))

    user = User(github_id=SEED_GITHUB_ID, login="seed-user")
    session.add(user)
    await session.flush()

    repo = Repository(
        user_id=user.id,
        owner=SEED_OWNER,
        name=SEED_NAME,
        default_branch="main",
        commit_sha=SEED_SHA,
        status=RepoStatus.READY,
        size_kb=12,
        file_count=len(SEED_FILES),
    )
    session.add(repo)
    await session.flush()
    session.add(UserRepo(user_id=user.id, repo_id=repo.id))
    await session.flush()

    files = {
        path: FileNode(
            repo_id=repo.id,
            path=path,
            language="python",
            loc=len(symbols) * LINES_PER_CHUNK,
        )
        for path, symbols in SEED_FILES.items()
    }
    session.add_all(files.values())
    await session.flush()

    edges = [
        DependencyEdge(source_id=files[source].id, target_id=files[target].id)
        for source, target in SEED_INTERNAL_EDGES
    ] + [
        DependencyEdge(source_id=files[source].id, external_pkg=package)
        for source, package in SEED_EXTERNAL_EDGES
    ]

    chunks = []
    for path, symbols in SEED_FILES.items():
        for position, symbol in enumerate(symbols):
            start_line = position * LINES_PER_CHUNK + 1
            content = f'def {symbol}():\n    """Fake {symbol} in {path}."""\n    ...'
            chunks.append(
                CodeChunk(
                    repo_id=repo.id,
                    file_id=files[path].id,
                    path=path,
                    start_line=start_line,
                    end_line=start_line + 2,
                    symbol=symbol,
                    kind="function",
                    content=content,
                    embedding=fake_embedding(content),
                )
            )

    session.add_all(edges)
    session.add_all(chunks)
    session.add_all(
        [
            IngestionJob(repo_id=repo.id, stage=JobStage.DONE, progress=100),
            RepoSummary(
                repo_id=repo.id,
                summary="A small fake web app used for local development.",
                stack={"language": "python", "framework": "fastapi"},
                run_steps=["uv sync", "uv run uvicorn app.main:create_app --factory"],
            ),
            Analysis(repo_id=repo.id, kind=AnalysisKind.RISK, findings={"items": []}),
        ]
    )
    await session.commit()

    return {
        "users": 1,
        "repositories": 1,
        "ingestion_jobs": 1,
        "file_nodes": len(files),
        "dependency_edges": len(edges),
        "code_chunks": len(chunks),
        "repo_summaries": 1,
        "analyses": 1,
    }


async def main() -> None:
    async with async_session_factory() as session:
        counts = await seed(session)
    await engine.dispose()
    print(f"Seeded {SEED_OWNER}/{SEED_NAME}:")
    for table, count in counts.items():
        print(f"  {table}: {count}")


if __name__ == "__main__":
    asyncio.run(main())
