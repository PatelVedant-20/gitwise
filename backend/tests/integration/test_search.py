"""The generated tsv column, vector search and the search indexes."""

from collections.abc import Callable

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CodeChunk, FileNode, Repository

Embedder = Callable[[str], list[float]]


def chunk(
    repo: Repository, file_node: FileNode, content: str, embedding: list[float] | None = None
) -> CodeChunk:
    return CodeChunk(
        repo_id=repo.id,
        file_id=file_node.id,
        path=file_node.path,
        start_line=1,
        end_line=1,
        kind="window",
        content=content,
        embedding=embedding,
    )


async def matches(session: AsyncSession, word: str) -> int:
    query = text("SELECT count(*) FROM code_chunks WHERE tsv @@ plainto_tsquery('simple', :word)")
    return (await session.execute(query, {"word": word})).scalar_one()


async def test_tsv_is_generated_and_follows_content(
    db_session: AsyncSession, repo: Repository, file_node: FileNode
) -> None:
    row = chunk(repo, file_node, "def login(): ...")
    db_session.add(row)
    await db_session.flush()
    assert await matches(db_session, "login") == 1

    row.content = "def logout(): ..."
    await db_session.flush()
    assert await matches(db_session, "login") == 0
    assert await matches(db_session, "logout") == 1


async def test_cosine_distance_returns_the_nearest_chunk_first(
    db_session: AsyncSession,
    repo: Repository,
    file_node: FileNode,
    fake_embedder: Embedder,
) -> None:
    rows = [chunk(repo, file_node, name, fake_embedder(name)) for name in ("a", "b", "c")]
    db_session.add_all([*rows, chunk(repo, file_node, "not embedded yet")])
    await db_session.flush()

    distance = CodeChunk.embedding.cosine_distance(fake_embedder("b"))
    nearest, value = (
        await db_session.execute(
            select(CodeChunk.content, distance)
            .where(CodeChunk.repo_id == repo.id)
            .order_by(distance)
            .limit(1)
        )
    ).one()

    assert nearest == "b"
    assert abs(value) < 1e-6


async def test_search_indexes_exist(db_session: AsyncSession) -> None:
    result = await db_session.execute(
        text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'code_chunks'")
    )
    indexes = {row.indexname: row.indexdef for row in result}

    assert "USING hnsw" in indexes["ix_code_chunks_embedding"]
    assert "vector_cosine_ops" in indexes["ix_code_chunks_embedding"]
    assert "USING gin" in indexes["ix_code_chunks_tsv"]
