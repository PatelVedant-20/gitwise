"""add ingestion_jobs.chunks_embedded and chunks_to_embed

Embedding progress as counts ("412 of 900 chunks"), because the percentage only moves a few
points while embedding. NULL until embedding starts, and for jobs that finished before this.

Revision ID: g7c9e1f25478
Revises: f6b8d0e14367
Create Date: 2026-12-20 14:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "g7c9e1f25478"
down_revision: str | Sequence[str] | None = "f6b8d0e14367"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ingestion_jobs", sa.Column("chunks_embedded", sa.Integer(), nullable=True))
    op.add_column("ingestion_jobs", sa.Column("chunks_to_embed", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("ingestion_jobs", "chunks_to_embed")
    op.drop_column("ingestion_jobs", "chunks_embedded")
