from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CodeChunk, DependencyEdge, FileNode, Repository
from app.services.filters import SourceText, split_lines
from app.services.graph import extract_imports
from app.services.languages import language_for_path
from app.services.parser import chunk_file
from app.services.store import IndexWriter, clear_index, write_edges


def source(path: str, text: str) -> SourceText:
    return SourceText(path=path, text=text, size=len(text), loc=len(split_lines(text)))


async def write(writer: IndexWriter, path: str, text: str) -> None:
    await writer.add(
        source(path, text),
        language_for_path(path),
        chunk_file(path, text),
        extract_imports(path, text),
    )


async def count(session: AsyncSession, model: type) -> int:
    return await session.scalar(select(func.count()).select_from(model)) or 0


FILES = {
    "app/__init__.py": "",
    "app/a.py": "from app import b\nimport requests\n\n\ndef fa():\n    return 1\n",
    "app/b.py": "from app import a\n\n\nclass B:\n    def m(self):\n        pass\n",
}


async def test_files_chunks_and_edges_are_stored(
    db_session: AsyncSession, repo: Repository
) -> None:
    writer = IndexWriter(db_session, repo.id)
    for path, text in FILES.items():
        await write(writer, path, text)
    await writer.flush()
    edges = await write_edges(db_session, writer.file_ids, writer.imports)

    nodes = {n.path: n for n in (await db_session.scalars(select(FileNode))).all()}
    assert set(nodes) == set(FILES)
    assert nodes["app/a.py"].loc == 6
    assert nodes["app/a.py"].language == "python"
    assert nodes["app/__init__.py"].loc == 0

    chunks = (await db_session.scalars(select(CodeChunk).where(CodeChunk.path == "app/a.py"))).all()
    function = next(c for c in chunks if c.symbol == "fa")
    assert (function.start_line, function.end_line, function.kind) == (5, 6, "function")
    assert function.file_id == nodes["app/a.py"].id
    assert function.repo_id == repo.id
    assert function.embedding is None

    stored = (await db_session.scalars(select(DependencyEdge))).all()
    assert edges == len(stored)
    internal = {(e.source_id, e.target_id) for e in stored if e.target_id is not None}
    a, b = nodes["app/a.py"].id, nodes["app/b.py"].id
    assert {(a, b), (b, a)} <= internal  # the circular import
    assert {e.external_pkg for e in stored if e.external_pkg} == {"requests"}


async def test_batches_are_bounded_and_nothing_is_lost(
    db_session: AsyncSession, repo: Repository
) -> None:
    writer = IndexWriter(db_session, repo.id, batch_size=4)
    for i in range(23):
        text = "".join(f"def f{i}_{j}():\n    return {j}\n\n" for j in range(3))
        await write(writer, f"pkg/m{i}.py", text)
    await writer.flush()

    assert writer.files_written == 23
    assert await count(db_session, FileNode) == 23
    assert await count(db_session, CodeChunk) == writer.chunks_written == 23 * 3
    # Never more than a batch of files or chunk rows waiting, plus the file that crossed it.
    assert writer.max_pending_rows <= 4 + 4 + 3 + 1


async def test_a_flush_commits(db_session: AsyncSession, repo: Repository) -> None:
    writer = IndexWriter(db_session, repo.id, batch_size=2)
    for i in range(2):
        await write(writer, f"f{i}.py", "x = 1\n")
    # The second add reached the batch size, so it flushed on its own.
    assert writer.files_written == 2
    assert writer.pending_files == 0


async def test_flush_with_nothing_pending_is_a_no_op(
    db_session: AsyncSession, repo: Repository
) -> None:
    writer = IndexWriter(db_session, repo.id)
    await writer.flush()
    assert writer.files_written == 0


async def test_clear_index_removes_the_repository_index_only(
    db_session: AsyncSession, repo: Repository
) -> None:
    writer = IndexWriter(db_session, repo.id)
    for path, text in FILES.items():
        await write(writer, path, text)
    await writer.flush()
    await write_edges(db_session, writer.file_ids, writer.imports)
    assert await count(db_session, DependencyEdge) > 0

    await clear_index(db_session, repo.id)
    assert await count(db_session, FileNode) == 0
    assert await count(db_session, CodeChunk) == 0
    assert await count(db_session, DependencyEdge) == 0
    assert await db_session.get(Repository, repo.id) is not None


async def test_chunks_slice_back_to_the_stored_source(
    db_session: AsyncSession, repo: Repository
) -> None:
    text = FILES["app/b.py"]
    writer = IndexWriter(db_session, repo.id)
    await write(writer, "app/b.py", text)
    await writer.flush()
    lines = split_lines(text)
    for chunk in (await db_session.scalars(select(CodeChunk))).all():
        assert chunk.content == "\n".join(lines[chunk.start_line - 1 : chunk.end_line])
