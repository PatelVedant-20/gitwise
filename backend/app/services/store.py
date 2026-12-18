"""Writes an indexed repository to Postgres in bounded batches.

Memory stays flat: at most `batch_size` files or chunk rows wait in the writer, and each
flush is its own transaction. Nothing here ever holds a whole repository.
"""

import logging
from collections.abc import Iterator
from dataclasses import dataclass, field

from sqlalchemy import delete, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CodeChunk, DependencyEdge, FileNode
from app.services.filters import SourceText
from app.services.graph import ImportRef, PathIndex, resolve_imports
from app.services.parser import Chunk, uncovered_lines

logger = logging.getLogger("app.store")

BATCH_SIZE = 500


@dataclass
class _PendingFile:
    row: dict[str, object]
    chunks: list[Chunk]


@dataclass
class IndexWriter:
    session: AsyncSession
    repo_id: int
    batch_size: int = BATCH_SIZE
    # Small per-file facts kept for the graph step: ids, and the unresolved imports.
    file_ids: dict[str, int] = field(default_factory=dict)
    imports: dict[str, list[ImportRef]] = field(default_factory=dict)
    files_written: int = 0
    chunks_written: int = 0
    max_pending_rows: int = 0  # The most rows ever buffered. Tests assert it stays bounded.
    _pending: list[_PendingFile] = field(default_factory=list)
    _pending_chunks: int = 0

    async def add(
        self,
        source: SourceText,
        language: str | None,
        chunks: list[Chunk],
        refs: list[ImportRef],
        complexity: int | None = None,
    ) -> None:
        self._pending.append(
            _PendingFile(
                row={
                    "repo_id": self.repo_id,
                    "path": source.path,
                    "language": language,
                    "loc": source.loc,
                    "complexity": complexity,
                    "uncovered": _uncovered_json(source.text, chunks),
                },
                chunks=chunks,
            )
        )
        self._pending_chunks += len(chunks)
        if refs:
            self.imports[source.path] = refs
        self.max_pending_rows = max(
            self.max_pending_rows, len(self._pending) + self._pending_chunks
        )
        if len(self._pending) >= self.batch_size or self._pending_chunks >= self.batch_size:
            await self.flush()

    @property
    def pending_files(self) -> int:
        return len(self._pending)

    async def flush(self) -> None:
        """Insert everything buffered and commit."""
        if not self._pending:
            return
        result = await self.session.execute(
            insert(FileNode).returning(FileNode.id, FileNode.path),
            [pending.row for pending in self._pending],
        )
        for file_id, path in result.all():
            self.file_ids[path] = file_id

        chunk_rows = (
            {
                "repo_id": self.repo_id,
                "file_id": self.file_ids[str(pending.row["path"])],
                "path": pending.row["path"],
                "start_line": chunk.start_line,
                "end_line": chunk.end_line,
                "symbol": chunk.symbol,
                "kind": chunk.kind,
                "content": chunk.content,
            }
            for pending in self._pending
            for chunk in pending.chunks
        )
        for rows in _batches(chunk_rows, self.batch_size):
            await self.session.execute(insert(CodeChunk), rows)
            self.chunks_written += len(rows)

        self.files_written += len(self._pending)
        self._pending = []
        self._pending_chunks = 0
        await self.session.commit()


MAX_UNCOVERED = 20_000


def _uncovered_json(text: str, chunks: list[Chunk]) -> list[list[object]] | None:
    """The uncovered lines as JSON, or None if the chunks hold every line."""
    found = uncovered_lines(text, chunks)[:MAX_UNCOVERED]
    return [[number, line] for number, line in found] or None


def _batches[T](items: Iterator[T], size: int) -> Iterator[list[T]]:
    batch: list[T] = []
    for item in items:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


async def write_edges(
    session: AsyncSession,
    file_ids: dict[str, int],
    imports: dict[str, list[ImportRef]],
    batch_size: int = BATCH_SIZE,
) -> int:
    """Resolve every file's imports and insert the dependency edges. Returns the count."""
    index = PathIndex(file_ids)

    def rows() -> Iterator[dict[str, object]]:
        for path, refs in imports.items():
            for edge in resolve_imports(path, refs, index):
                yield {
                    "source_id": file_ids[path],
                    "target_id": file_ids[edge.target_path] if edge.target_path else None,
                    "external_pkg": edge.external_pkg,
                    "kind": "import",
                }

    total = 0
    for batch in _batches(rows(), batch_size):
        await session.execute(insert(DependencyEdge), batch)
        await session.commit()
        total += len(batch)
    return total


async def clear_index(session: AsyncSession, repo_id: int) -> None:
    """Remove files, chunks and edges of a repository, so a retry starts clean."""
    await session.execute(delete(CodeChunk).where(CodeChunk.repo_id == repo_id))
    # Edges go with their source files (ON DELETE CASCADE).
    await session.execute(delete(FileNode).where(FileNode.repo_id == repo_id))
    await session.commit()
