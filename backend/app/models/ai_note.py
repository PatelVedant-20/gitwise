from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AiNote(Base):
    """A short model-written text kept so it is only asked for once.

    `kind` is `file` (key: the file path) or `finding` (key: a stable id such as
    `complexity:app/main.py`). Rows belong to one snapshot and go with it.
    """

    __tablename__ = "ai_notes"
    # No separate (repo_id, kind) index: the unique constraint already provides one.
    __table_args__ = (UniqueConstraint("repo_id", "kind", "key"),)

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    key: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    # Hash of the numbers a finding note was written from; a different hash means it is stale.
    fingerprint: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
