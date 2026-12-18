from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class UserRepo(Base):
    """A user's link to a repository. Repository rows are shared (one per commit)."""

    __tablename__ = "user_repos"
    # The composite primary key serves lookups by user_id; this one serves repo_id.
    __table_args__ = (Index("ix_user_repos_repo_id", "repo_id"),)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    repo_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
