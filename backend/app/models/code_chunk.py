from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# The 'simple' config only lowercases and splits. 'english' would also stem and
# drop stop words, which mangles identifiers like getUserById.
TSV_EXPRESSION = "to_tsvector('simple', coalesce(symbol,'') || ' ' || path || ' ' || content)"


class CodeChunk(Base):
    __tablename__ = "code_chunks"
    # Line numbers are 1-based and end_line is inclusive. An off-by-one here
    # produces citations that point at the wrong lines.
    __table_args__ = (
        CheckConstraint("start_line >= 1", name="start_line_positive"),
        CheckConstraint("end_line >= start_line", name="line_order"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    # No foreign key yet: file_nodes arrives in the next commit, which adds it.
    file_id: Mapped[int] = mapped_column(Integer)
    # Copy of the file path, needed by the generated tsv column and for citations.
    path: Mapped[str] = mapped_column(Text)
    start_line: Mapped[int] = mapped_column(Integer)
    end_line: Mapped[int] = mapped_column(Integer)
    symbol: Mapped[str | None] = mapped_column(Text)
    # function, method, class or window
    kind: Mapped[str] = mapped_column(String(32))
    content: Mapped[str] = mapped_column(Text)
    # Filled in Phase 6. 768 dimensions: see ADR-0005.
    embedding: Mapped[list[float] | None] = mapped_column(Vector(768))
    tsv: Mapped[str] = mapped_column(TSVECTOR, Computed(TSV_EXPRESSION, persisted=True))
