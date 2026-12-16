from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, Identity, Integer, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AnalysisKind(StrEnum):
    COMMIT_INSIGHTS = "commit_insights"
    COMPLEXITY = "complexity"
    HOTSPOTS = "hotspots"
    RISK = "risk"


class Analysis(Base):
    __tablename__ = "analyses"
    # One row per kind per repository, so a re-run updates the existing row.
    # No separate (repo_id, kind) index: the unique constraint already provides one.
    __table_args__ = (UniqueConstraint("repo_id", "kind"),)

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    kind: Mapped[AnalysisKind] = mapped_column(
        Enum(
            AnalysisKind,
            native_enum=False,
            length=32,
            values_callable=lambda e: [m.value for m in e],
        )
    )
    findings: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
