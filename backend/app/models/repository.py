from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RepoStatus(StrEnum):
    QUEUED = "queued"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (UniqueConstraint("owner", "name", "commit_sha"),)

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    # Only records who imported it first. One (owner, name, commit_sha) row is shared
    # between users, and access goes through user_repos (ADR-0008). SET NULL keeps the
    # shared row when that first user is deleted.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # owner and name keep the canonical casing returned by GitHub, not what the
    # user typed, so the unique constraint does not see two casings of one repo.
    owner: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    default_branch: Mapped[str] = mapped_column(String(255))
    commit_sha: Mapped[str] = mapped_column(String(40))
    status: Mapped[RepoStatus] = mapped_column(
        Enum(
            RepoStatus,
            native_enum=False,
            length=16,
            values_callable=lambda e: [m.value for m in e],
        ),
        server_default=RepoStatus.QUEUED.value,
    )
    size_kb: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    file_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
