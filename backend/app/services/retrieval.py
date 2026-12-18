"""Finding the chunks of a repository that answer a question.

Everything here is scoped to one `repo_id`. A repository row is one snapshot, an
(owner, name, commit SHA) triple (ADR-0010), so filtering on `repo_id` is filtering on the
repository's current SHA: chunks of older or other snapshots can never be returned.
"""

import logging
from dataclasses import dataclass

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CodeChunk
from app.models.code_chunk import EMBEDDING_DIM

logger = logging.getLogger("app.retrieval")

DEFAULT_LIMIT = 30

# An HNSW index finds the nearest vectors of the whole table and only then applies the repo
# filter. With many repositories in the table, a small repository can therefore get far fewer
# rows than asked for: its chunks are not among the nearest `ef_search` of everyone's.
# Iterative scan (pgvector 0.8+) keeps scanning the index until enough rows pass the filter.
# `relaxed_order` is faster than `strict_order`; the few rows it may return slightly out of
# order are sorted below. `max_scan_tuples` bounds how far one query may scan.
EF_SEARCH = 100
ITERATIVE_SCAN = "relaxed_order"
MAX_SCAN_TUPLES = 20_000


@dataclass(frozen=True)
class ChunkHit:
    chunk_id: int
    path: str
    start_line: int
    end_line: int
    symbol: str | None
    content: str
    distance: float


_COLUMNS = (
    CodeChunk.id,
    CodeChunk.path,
    CodeChunk.start_line,
    CodeChunk.end_line,
    CodeChunk.symbol,
    CodeChunk.content,
)


async def _tune_index_scan(session: AsyncSession) -> None:
    """SET LOCAL: lasts until the end of the current transaction, then reverts by itself."""
    await session.execute(
        text(
            "SELECT set_config('hnsw.ef_search', :ef, true),"
            " set_config('hnsw.iterative_scan', :mode, true),"
            " set_config('hnsw.max_scan_tuples', :tuples, true)"
        ),
        {"ef": str(EF_SEARCH), "mode": ITERATIVE_SCAN, "tuples": str(MAX_SCAN_TUPLES)},
    )


async def vector_search(
    session: AsyncSession,
    repo_id: int,
    query_embedding: list[float],
    limit: int = DEFAULT_LIMIT,
) -> list[ChunkHit]:
    """The `limit` chunks of the repository nearest to the query by cosine distance.

    Chunks without an embedding are skipped. Returns fewer than `limit` only when the
    repository has fewer embedded chunks than that.
    """
    if len(query_embedding) != EMBEDDING_DIM:
        raise ValueError(f"query embedding must have {EMBEDDING_DIM} values")
    if limit < 1:
        return []

    await _tune_index_scan(session)
    hits = await _query(session, repo_id, query_embedding, limit)
    if len(hits) < limit and await _has_more(session, repo_id, len(hits), limit):
        # The index gave up before filling the page (it hit max_scan_tuples, or the server's
        # pgvector has no iterative scan). Scan the repository's own rows exactly instead.
        logger.info(
            "vector search fell back to an exact scan",
            extra={"repo_id": repo_id, "indexed_hits": len(hits), "limit": limit},
        )
        hits = await _query(session, repo_id, query_embedding, limit, exact=True)
    hits.sort(key=lambda hit: hit.distance)
    return hits


async def _query(
    session: AsyncSession,
    repo_id: int,
    query_embedding: list[float],
    limit: int,
    *,
    exact: bool = False,
) -> list[ChunkHit]:
    distance = CodeChunk.embedding.cosine_distance(query_embedding).label("distance")
    # `distance + 0` is the same order, but no index can serve it, so the planner has to read
    # the repository's rows and sort them: an exact answer whatever the plan flags are.
    order = distance + 0 if exact else distance
    rows = await session.execute(
        select(*_COLUMNS, distance)
        .where(CodeChunk.repo_id == repo_id, CodeChunk.embedding.is_not(None))
        .order_by(order)
        .limit(limit)
    )
    return [
        ChunkHit(
            chunk_id=row.id,
            path=row.path,
            start_line=row.start_line,
            end_line=row.end_line,
            symbol=row.symbol,
            content=row.content,
            distance=float(row.distance),
        )
        for row in rows
    ]


async def _has_more(session: AsyncSession, repo_id: int, found: int, limit: int) -> bool:
    """Does the repository have more embedded chunks than `found`, up to `limit`?"""
    counted = await session.scalar(
        select(func.count()).select_from(
            select(CodeChunk.id)
            .where(CodeChunk.repo_id == repo_id, CodeChunk.embedding.is_not(None))
            .limit(limit)
            .subquery()
        )
    )
    return int(counted or 0) > found
