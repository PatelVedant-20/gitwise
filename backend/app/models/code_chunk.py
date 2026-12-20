from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# The 'simple' config only lowercases and splits. 'english' would also stem and
# drop stop words, which mangles identifiers like getUserById.
# Fixed in the schema and treated as permanent: see ADR-0005.
EMBEDDING_DIM = 768
# The text is indexed twice in one vector: as written, and with `.`, `/`, `:` and `-` turned into
# spaces. The first keeps `bcrypt.hash` and `app/auth.py` searchable whole; the second adds the
# parts (`bcrypt`, `hash`, `app`, `auth`, `py`), which the parser would otherwise glue into one
# host-name or file-path token. See ADR-0018.
_TSV_TEXT = "coalesce(symbol,'') || ' ' || path || ' ' || content"
TSV_EXPRESSION = (
    f"to_tsvector('simple', {_TSV_TEXT} || ' ' || regexp_replace({_TSV_TEXT}, '[./:-]+', ' ', 'g'))"
)


class CodeChunk(Base):
    __tablename__ = "code_chunks"
    # Line numbers are 1-based and end_line is inclusive. An off-by-one here
    # produces citations that point at the wrong lines.
    __table_args__ = (
        CheckConstraint("start_line >= 1", name="start_line_positive"),
        CheckConstraint("end_line >= start_line", name="line_order"),
        # Approximate nearest-neighbour search by cosine distance (<=>).
        Index(
            "ix_code_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_with={"m": 16, "ef_construction": 64},
        ),
        Index("ix_code_chunks_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_code_chunks_reuse",
            "embedding_model",
            "content_hash",
            postgresql_where=text("embedding IS NOT NULL"),
        ),
        Index("ix_code_chunks_repo_id", "repo_id"),
        Index("ix_code_chunks_file_id", "file_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    file_id: Mapped[int] = mapped_column(ForeignKey("file_nodes.id", ondelete="CASCADE"))
    # Copy of the file path, needed by the generated tsv column and for citations.
    path: Mapped[str] = mapped_column(Text)
    start_line: Mapped[int] = mapped_column(Integer)
    end_line: Mapped[int] = mapped_column(Integer)
    symbol: Mapped[str | None] = mapped_column(Text)
    # function, method, class, interface, enum, type, module (code outside any symbol)
    # or window (a fixed block of lines in a file we do not parse)
    kind: Mapped[str] = mapped_column(String(32))
    content: Mapped[str] = mapped_column(Text)
    # Filled in by the embedding stage; NULL until then. See ADR-0005.
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    # True for chunks that are stored and searchable by words but never embedded: tests,
    # generated files and anything past the per-repository cap (see services/embed_policy.py).
    keyword_only: Mapped[bool] = mapped_column(Boolean, server_default=false())
    # Which model made `embedding`, and a SHA-256 of the exact text that was embedded. Together
    # they let an identical chunk reuse a vector instead of asking the provider again. NULL on
    # rows made before this existed, which are simply never reused.
    embedding_model: Mapped[str | None] = mapped_column(String(128))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    tsv: Mapped[str] = mapped_column(TSVECTOR, Computed(TSV_EXPRESSION, persisted=True))
