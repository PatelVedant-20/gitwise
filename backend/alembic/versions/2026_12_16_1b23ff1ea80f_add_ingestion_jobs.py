"""add ingestion jobs

Revision ID: 1b23ff1ea80f
Revises: 50162ba0781f
Create Date: 2026-12-16 22:06:51.332327
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "1b23ff1ea80f"
down_revision: str | Sequence[str] | None = "50162ba0781f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ingestion_jobs",
        sa.Column("id", sa.Integer(), sa.Identity(), nullable=False),
        sa.Column("repo_id", sa.Integer(), nullable=False),
        sa.Column(
            "stage",
            sa.Enum(
                "queued",
                "downloading",
                "parsing",
                "embedding",
                "summarizing",
                "done",
                "failed",
                name="jobstage",
                native_enum=False,
                length=16,
            ),
            server_default="queued",
            nullable=False,
        ),
        sa.Column("progress", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "progress >= 0 AND progress <= 100",
            name=op.f("ck_ingestion_jobs_progress_range"),
        ),
        sa.ForeignKeyConstraint(
            ["repo_id"],
            ["repositories.id"],
            name=op.f("fk_ingestion_jobs_repo_id_repositories"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ingestion_jobs")),
        sa.UniqueConstraint("repo_id", name=op.f("uq_ingestion_jobs_repo_id")),
    )


def downgrade() -> None:
    op.drop_table("ingestion_jobs")
