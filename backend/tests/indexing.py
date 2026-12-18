"""Index a directory the way the ingest task does, for tests that need realistic rows."""

from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.complexity import measure_file
from app.services.filters import iter_source_files
from app.services.graph import extract_imports
from app.services.languages import language_for_path
from app.services.parser import chunk_file
from app.services.risk import ScanCollector
from app.services.store import IndexWriter, write_edges


async def index_directory(session: AsyncSession, repo_id: int, root: Path) -> ScanCollector:
    """Files, chunks, uncovered lines, complexity and edges for `root`. Returns the scan."""
    writer = IndexWriter(session, repo_id)
    scan = ScanCollector()
    for source in iter_source_files(root):
        scan.add_file(source.path, source.text)
        await writer.add(
            source,
            language_for_path(source.path),
            chunk_file(source.path, source.text),
            extract_imports(source.path, source.text),
            measure_file(source.path, source.text).max_ccn,
        )
    await writer.flush()
    await write_edges(session, writer.file_ids, writer.imports)
    return scan
