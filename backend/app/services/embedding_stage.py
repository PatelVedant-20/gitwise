"""The embedding stage of ingestion: fill `code_chunks.embedding` where it is NULL.

Resumable by construction. Only rows with a NULL embedding are read, in id order, a batch at
a time, and each batch is committed before the next is requested. A crash, a worker restart
or a quota stop therefore loses at most one batch, and running the stage again carries on
where it left off. Nothing here ever deletes parsed data.
"""

import hashlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import Table, bindparam, func, select, text, update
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


def text_hash(text_to_embed: str) -> str:
    """SHA-256 of the exact text sent to the provider, as hex."""
    return hashlib.sha256(text_to_embed.encode("utf-8")).hexdigest()


HASH_BATCH = 500

# Copy a vector from any chunk made by the same model from the same text. The inner query is
# limited to the hashes this repository is still waiting for.
_REUSE = text(
    """
    UPDATE code_chunks AS c
    SET embedding = src.embedding, embedding_model = :model
    FROM (
        SELECT DISTINCT ON (content_hash) content_hash, embedding
        FROM code_chunks
        WHERE embedding_model = :model AND embedding IS NOT NULL
          AND content_hash IN (
              SELECT content_hash FROM code_chunks
              WHERE repo_id = :repo_id AND embedding IS NULL AND keyword_only = false
                AND content_hash IS NOT NULL)
    ) AS src
    WHERE c.repo_id = :repo_id AND c.embedding IS NULL AND c.keyword_only = false
      AND c.content_hash = src.content_hash
    """
)


async def reuse_embeddings(session: AsyncSession, repo_id: int, model: str) -> int:
    """Fill vectors from identical chunks already embedded with `model`. Returns how many.

    Hashes every chunk that will be embedded, then copies. It must run while the repository's
    older snapshot still exists, because that is where most of the vectors come from.
    """
    while True:
        rows = (
            await session.execute(
                select(CodeChunk.id, CodeChunk.path, CodeChunk.symbol, CodeChunk.content)
                .where(
                    CodeChunk.repo_id == repo_id,
                    CodeChunk.keyword_only.is_(False),
                    CodeChunk.content_hash.is_(None),
                )
                .order_by(CodeChunk.id)
                .limit(HASH_BATCH)
            )
        ).all()
        if not rows:
            break
        table: Table = CodeChunk.__table__  # type: ignore[assignment]
        await session.execute(
            update(table)
            .where(table.c.id == bindparam("chunk_id"))
            .values(content_hash=bindparam("digest")),
            [
                {
                    "chunk_id": row.id,
                    "digest": text_hash(embedding_text(row.path, row.symbol, row.content)),
                }
                for row in rows
            ],
        )
    if not model:
        await session.commit()
        return 0
    result = await session.execute(_REUSE, {"repo_id": repo_id, "model": model})
    await session.commit()
    reused = int(result.rowcount or 0)  # type: ignore[attr-defined]
    logger.info("embeddings reused", extra={"repo_id": repo_id, "reused": reused})
    return reused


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
    model: str = "",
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
        .values(
            embedding=bindparam("vector"),
            content_hash=bindparam("digest"),
            embedding_model=bindparam("model_name"),
        )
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
        # Identical texts in one batch are sent once.
        digests = [text_hash(text_) for text_ in texts]
        first: dict[str, int] = {}
        for position, digest in enumerate(digests):
            first.setdefault(digest, position)
        try:
            unique = await provider.embed_documents([texts[i] for i in first.values()])
        except ThrottleError as exc:
            logger.info(
                "embedding paused for quota",
                extra={"repo_id": repo_id, "embedded": embedded, "retry_after": exc.retry_after},
            )
            raise QuotaPaused(exc.retry_after, embedded, state.total, reason=exc.bucket) from exc
        except EmbeddingError as exc:
            raise EmbeddingStageError(str(exc)) from exc
        if len(unique) != len(first):
            raise EmbeddingStageError("provider returned the wrong number of vectors")
        by_digest = dict(zip(first, unique, strict=True))
        vectors = [by_digest[digest] for digest in digests]
        await session.execute(
            write,
            [
                {
                    "chunk_id": row.id,
                    "vector": vector,
                    "digest": digest,
                    "model_name": model or None,
                }
                for row, vector, digest in zip(rows, vectors, digests, strict=True)
            ],
        )
        await session.commit()  # A crash after this line never repeats this batch.
        embedded += len(rows)
        if on_batch is not None:
            await on_batch(embedded, state.total)
    return Coverage(embedded=embedded, total=state.total)
