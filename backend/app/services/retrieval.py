"""Finding the chunks of a repository that answer a question.

Everything here is scoped to one `repo_id`. A repository row is one snapshot, an
(owner, name, commit SHA) triple (ADR-0010), so filtering on `repo_id` is filtering on the
repository's current SHA: chunks of older or other snapshots can never be returned.
"""

import asyncio
import logging
import math
import re
from collections.abc import Hashable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import ColumnElement, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CodeChunk
from app.models.code_chunk import EMBEDDING_DIM
from app.services.job_events import SessionMaker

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
    """A chunk found by one search. `distance` is set by vector search, `text_rank` by
    full-text search."""

    chunk_id: int
    path: str
    start_line: int
    end_line: int
    symbol: str | None
    content: str
    distance: float | None = None
    text_rank: float | None = None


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
    hits.sort(key=lambda hit: math.inf if hit.distance is None else hit.distance)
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


# ---- full-text search -------------------------------------------------------------------------

MAX_TERMS = 12
MAX_TERM_LENGTH = 80
# What a question is made of apart from what it asks about. ts_rank does not weigh how rare a
# word is, so these would count as much as a function name and swamp the ranking.
STOP_WORDS = frozenset(
    """a about after all also an and any are as at be been being but by can could did do does
    doing for from had has have how i if in into is it its just me my of on or our should so
    some than that the their them then there these they this those to up us was we were what
    when where which who why will with would you your""".split()
)
_TERM = re.compile(r"\w+(?:[./:-]\w+)*")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def search_terms(query: str) -> list[str]:
    """Words worth searching for in a question or an identifier, in order, without repeats.

    Keeps identifiers and paths whole (`get_user`, `app/auth.py`), drops filler words and
    anything longer than a sane identifier, and keeps at most MAX_TERMS. A camelCase word also
    yields its parts, so `getUserName` finds code written as `get_user_name`.
    """
    terms: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        key = term.lower()
        if key in seen or key in STOP_WORDS or len(term) > MAX_TERM_LENGTH:
            return
        seen.add(key)
        terms.append(term)

    for match in _TERM.finditer(query):
        word = match.group(0)
        if not any(ch.isalnum() for ch in word):
            continue
        add(word)
        parts = _CAMEL_BOUNDARY.split(word)
        if len(parts) > 1 and all(part.isalnum() for part in parts):
            add(" ".join(parts))  # One term: all of the parts, as in get_user_name
    return terms[:MAX_TERMS]


def _tsquery(terms: list[str]) -> ColumnElement[Any]:
    """One plainto_tsquery per term (so no user text is ever parsed as query syntax), ORed."""
    queries = [func.plainto_tsquery("simple", term) for term in terms]
    combined: ColumnElement[Any] = queries[0]
    for query in queries[1:]:
        combined = combined.op("||")(query)
    return combined


async def full_text_search(
    session: AsyncSession, repo_id: int, query: str, limit: int = DEFAULT_LIMIT
) -> list[ChunkHit]:
    """Chunks of the repository that contain any of the query's terms, best match first.

    An empty or punctuation-only query matches nothing and does not touch the database.
    """
    terms = search_terms(query)
    if not terms or limit < 1:
        return []
    tsquery = _tsquery(terms)
    rank = func.ts_rank(CodeChunk.tsv, tsquery, 1).label("rank")
    rows = await session.execute(
        select(*_COLUMNS, rank)
        .where(CodeChunk.repo_id == repo_id, CodeChunk.tsv.op("@@")(tsquery))
        .order_by(rank.desc(), CodeChunk.id)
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
            text_rank=float(row.rank),
        )
        for row in rows
    ]


# ---- fusion ---------------------------------------------------------------------------------

RRF_K = 60


def rrf_fuse[K: Hashable](rankings: Sequence[Sequence[K]], k: int = RRF_K) -> list[tuple[K, float]]:
    """Reciprocal rank fusion: an item's score is the sum of 1 / (k + rank) over the rankings
    it appears in, with rank starting at 1. Best score first; ties go to the item that ranked
    higher somewhere, then to the one seen first.
    """
    scores: dict[K, float] = {}
    best_rank: dict[K, int] = {}
    first_seen: dict[K, int] = {}
    for ranking in rankings:
        counted: set[K] = set()
        for position, item in enumerate(ranking, start=1):
            if item in counted:
                continue  # A repeat within one ranking adds nothing
            counted.add(item)
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + position)
            best_rank[item] = min(best_rank.get(item, position), position)
            first_seen.setdefault(item, len(first_seen))
    ordered = sorted(scores, key=lambda item: (-scores[item], best_rank[item], first_seen[item]))
    return [(item, scores[item]) for item in ordered]


@dataclass(frozen=True)
class FusedHit:
    hit: ChunkHit
    score: float
    # 1-based position in each search, None when that search did not return the chunk.
    vector_rank: int | None
    text_rank: int | None


async def hybrid_search(
    sessions: SessionMaker,
    repo_id: int,
    query: str,
    query_embedding: list[float] | None,
    limit: int = DEFAULT_LIMIT,
) -> list[FusedHit]:
    """Vector and full-text search run at the same time and are fused with RRF.

    Each search gets its own session: a session is never shared between concurrent tasks.
    Without a query embedding (for example when embedding quota is out) only full-text search
    runs, so a question can still be answered.
    """

    async def vector() -> list[ChunkHit]:
        if query_embedding is None:
            return []
        async with sessions() as session:
            return await vector_search(session, repo_id, query_embedding, limit)

    async def text_search() -> list[ChunkHit]:
        async with sessions() as session:
            return await full_text_search(session, repo_id, query, limit)

    by_vector, by_text = await asyncio.gather(vector(), text_search())
    chunks = {hit.chunk_id: hit for hit in by_vector}
    for hit in by_text:
        if hit.chunk_id in chunks:  # Keep both scores on the one hit
            chunks[hit.chunk_id] = replace(chunks[hit.chunk_id], text_rank=hit.text_rank)
        else:
            chunks[hit.chunk_id] = hit
    vector_ranks = {hit.chunk_id: i for i, hit in enumerate(by_vector, start=1)}
    text_ranks = {hit.chunk_id: i for i, hit in enumerate(by_text, start=1)}
    fused = rrf_fuse([[h.chunk_id for h in by_vector], [h.chunk_id for h in by_text]])
    return [
        FusedHit(chunks[chunk_id], score, vector_ranks.get(chunk_id), text_ranks.get(chunk_id))
        for chunk_id, score in fused[:limit]
    ]
