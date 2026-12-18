"""Seed repositories with embedded chunks quickly, for the retrieval tests."""

from dataclasses import dataclass

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.seed import fake_embedding
from app.models import CodeChunk, FileNode, Repository, RepoStatus


@dataclass(frozen=True)
class SeededRepo:
    repo_id: int
    file_id: int
    chunk_ids: list[int]
    contents: list[str]


async def seed_repo(
    session: AsyncSession,
    name: str,
    contents: list[str],
    *,
    embed: bool | list[bool] = True,
    path: str = "app/module.py",
    sha: str | None = None,
) -> SeededRepo:
    """A READY repository with one file and one chunk per entry of `contents`.

    A chunk's embedding is `fake_embedding(content)`, so searching with that same text finds
    it first. `embed` can be a list to leave some chunks without a vector.
    """
    repo = Repository(
        owner="seed",
        name=name,
        default_branch="main",
        commit_sha=sha or f"{abs(hash(name)) % 10**40:040d}",
        status=RepoStatus.READY,
    )
    session.add(repo)
    await session.flush()
    node = FileNode(repo_id=repo.id, path=path, language="python", loc=len(contents))
    session.add(node)
    await session.flush()
    flags = embed if isinstance(embed, list) else [embed] * len(contents)
    rows = [
        {
            "repo_id": repo.id,
            "file_id": node.id,
            "path": path,
            "start_line": i + 1,
            "end_line": i + 1,
            "symbol": f"symbol_{i}",
            "kind": "function",
            "content": content,
            "embedding": fake_embedding(content) if flags[i] else None,
        }
        for i, content in enumerate(contents)
    ]
    chunk_ids: list[int] = []
    for start in range(0, len(rows), 500):
        result = await session.execute(
            insert(CodeChunk).returning(CodeChunk.id), rows[start : start + 500]
        )
        chunk_ids.extend(result.scalars())
    return SeededRepo(repo.id, node.id, chunk_ids, contents)
