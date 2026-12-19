from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class JobStage(StrEnum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    PARSING = "parsing"
    EMBEDDING = "embedding"
    SUMMARIZING = "summarizing"
    DONE = "done"
    FAILED = "failed"


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"
    __table_args__ = (CheckConstraint("progress >= 0 AND progress <= 100", name="progress_range"),)

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    # Unique: one job per repository.
    repo_id: Mapped[int] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), unique=True
    )
    stage: Mapped[JobStage] = mapped_column(
        Enum(
            JobStage,
            native_enum=False,
            length=16,
            values_callable=lambda e: [m.value for m in e],
        ),
        server_default=JobStage.QUEUED.value,
    )
    progress: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Both are safe to show to users. The full exception goes to the logs, with the job id.
    error_code: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(Text)
    # What the embedding policy decided, so the page can say how many chunks are searched by
    # words only. NULL for jobs that ran before it existed.
    chunks_total: Mapped[int | None] = mapped_column(Integer)
    chunks_keyword_only: Mapped[int | None] = mapped_column(Integer)
    chunks_capped: Mapped[int | None] = mapped_column(Integer)
    # Embedding progress: chunks that have a vector out of the chunks that will get one.
    chunks_embedded: Mapped[int | None] = mapped_column(Integer)
    chunks_to_embed: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
