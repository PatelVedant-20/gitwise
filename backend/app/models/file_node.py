from typing import Any

from sqlalchemy import ForeignKey, Identity, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class FileNode(Base):
    __tablename__ = "file_nodes"
    # No separate (repo_id, path) index: the unique constraint already provides
    # one, and it also serves lookups by repo_id alone.
    __table_args__ = (UniqueConstraint("repo_id", "path"),)

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(32))
    loc: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Maximum cyclomatic complexity of any function in the file.
    complexity: Mapped[int | None] = mapped_column(Integer)
    # Number of commits touching the file in the last 6 months.
    churn: Mapped[int | None] = mapped_column(Integer)
    # Lines with code that no chunk holds (a class's closing brace), as [[line, text], ...].
    # Chunks plus these rebuild the file. Null when every line is in a chunk.
    uncovered: Mapped[list[list[Any]] | None] = mapped_column(JSONB(none_as_null=True))
