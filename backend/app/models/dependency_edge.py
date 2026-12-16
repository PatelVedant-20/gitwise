from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Identity, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class DependencyEdge(Base):
    __tablename__ = "dependency_edges"
    # An edge points either at a file in the repository or at an external package.
    __table_args__ = (
        CheckConstraint("num_nonnulls(target_id, external_pkg) = 1", name="target_xor_external"),
        Index("ix_dependency_edges_source_id", "source_id"),
        Index("ix_dependency_edges_target_id", "target_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("file_nodes.id", ondelete="CASCADE"))
    target_id: Mapped[int | None] = mapped_column(ForeignKey("file_nodes.id", ondelete="CASCADE"))
    external_pkg: Mapped[str | None] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(32), server_default="import")
