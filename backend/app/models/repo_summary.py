from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RepoSummary(Base):
    __tablename__ = "repo_summaries"

    # Primary key and foreign key: one summary per repository.
    repo_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True
    )
    summary: Mapped[str] = mapped_column(Text)
    stack: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # An ordered list of steps for running the project.
    run_steps: Mapped[list[Any] | None] = mapped_column(JSONB(none_as_null=True))
    architecture: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
