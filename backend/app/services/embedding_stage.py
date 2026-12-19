"""The embedding stage of ingestion: fill `code_chunks.embedding` where it is NULL.

Resumable by construction. Only rows with a NULL embedding are read, in id order, a batch at
a time, and each batch is committed before the next is requested. A crash, a worker restart
or a quota stop therefore loses at most one batch, and running the stage again carries on
where it left off. Nothing here ever deletes parsed data.
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import Table, bindparam, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CodeChunk
from app.services.embeddings import EmbeddingError, EmbeddingProvider
from app.services.ingest_errors import EmbeddingStageError, QuotaPaused
from app.services.throttle import ThrottleError

logger = logging.getLogger("app.embedding_stage")

# Called after each committed batch with (embedded so far, total chunks).
OnBatch = Callable[[int, int], Awaitable[None]]


@dataclass(frozen=True)
class Coverage:
    embedded: int
    total: int

    @property
    def complete(self) -> bool:
        return self.embedded >= self.total


def embedding_text(path: str, symbol: str | None, content: str) -> str:
    """What is embedded for a chunk: its location and name, then the code.

    The path and symbol carry meaning ("auth/login.py", "verify_password") that the code
    alone may not, and questions are often phrased in those words.
    """
    header = f"File: {path}"
    if symbol:
        header += f"\nSymbol: {symbol}"
    return f"{header}\n\n{content}"


async def coverage(session: AsyncSession, repo_id: int) -> Coverage:
    """How many of the repository's embeddable chunks have an embedding.

    Keyword-only chunks are not counted: they are never embedded, so they never hold it up.
    """
    row = (
        await session.execute(
            select(
                func.count(CodeChunk.id),
                func.count(CodeChunk.embedding),
            ).where(CodeChunk.repo_id == repo_id, CodeChunk.keyword_only.is_(False))
        )
    ).one()
    return Coverage(embedded=int(row[1]), total=int(row[0]))


async def embed_pending(
    session: AsyncSession,
    repo_id: int,
    provider: EmbeddingProvider,
    *,
    batch_size: int,
    on_batch: OnBatch | None = None,
) -> Coverage:
    """Embed every chunk of the repository that has no embedding yet.

    Returns the final coverage. Raises QuotaPaused when the quota is used up (everything done
    so far is already committed) and EmbeddingStageError for any other embedding failure.
    """
    state = await coverage(session, repo_id)
    if on_batch is not None:
        await on_batch(state.embedded, state.total)
    table: Table = CodeChunk.__table__  # type: ignore[assignment]
    write = (
        update(table)
        .where(table.c.id == bindparam("chunk_id"))
        .values(embedding=bindparam("vector"))
    )
    embedded = state.embedded
    while True:
        rows = (
            await session.execute(
                select(CodeChunk.id, CodeChunk.path, CodeChunk.symbol, CodeChunk.content)
                .where(
                    CodeChunk.repo_id == repo_id,
                    CodeChunk.embedding.is_(None),
                    CodeChunk.keyword_only.is_(False),
                )
                .order_by(CodeChunk.id)
                .limit(batch_size)
            )
        ).all()
        if not rows:
            break
        texts = [embedding_text(path, symbol, content) for _, path, symbol, content in rows]
        try:
            vectors = await provider.embed_documents(texts)
        except ThrottleError as exc:
            logger.info(
                "embedding paused for quota",
                extra={"repo_id": repo_id, "embedded": embedded, "retry_after": exc.retry_after},
            )
            raise QuotaPaused(exc.retry_after, embedded, state.total) from exc
        except EmbeddingError as exc:
            raise EmbeddingStageError(str(exc)) from exc
        if len(vectors) != len(rows):
            raise EmbeddingStageError("provider returned the wrong number of vectors")
        await session.execute(
            write,
            [
                {"chunk_id": row.id, "vector": vector}
                for row, vector in zip(rows, vectors, strict=True)
            ],
        )
        await session.commit()  # A crash after this line never repeats this batch.
        embedded += len(rows)
        if on_batch is not None:
            await on_batch(embedded, state.total)
    return Coverage(embedded=embedded, total=state.total)
