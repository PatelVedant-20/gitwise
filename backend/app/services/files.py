"""Reading a stored file back as text, from its chunks."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.file_text import clip, reconstruct_lines
from app.models import CodeChunk, FileNode


async def read_file_text(
    session: AsyncSession, node: FileNode, max_chars: int | None = None
) -> tuple[str, bool]:
    """The file's text and whether it was cut at `max_chars` (a limit on whole lines)."""
    rows = (
        await session.execute(
            select(CodeChunk.start_line, CodeChunk.end_line, CodeChunk.content).where(
                CodeChunk.file_id == node.id
            )
        )
    ).all()
    uncovered = [(int(number), str(text)) for number, text in (node.uncovered or [])]
    parts = [(int(start), int(end), str(content)) for start, end, content in rows]
    lines = reconstruct_lines(parts, uncovered, node.loc)
    return clip(lines) if max_chars is None else clip(lines, max_chars)
