"""add keyword-only chunks and the embedding policy counters

`code_chunks.keyword_only` marks chunks that are stored and searchable by words but never
embedded (tests, generated files, anything over the per-repository cap). The job counters let
the page say how many. Existing rows keep false and NULL, so nothing about them changes.

Revision ID: e5a7c9d03256
Revises: d4f6b8c02145
Create Date: 2026-12-20 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e5a7c9d03256"
down_revision: str | Sequence[str] | None = "d4f6b8c02145"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "code_chunks",
        sa.Column("keyword_only", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    for name in ("chunks_total", "chunks_keyword_only", "chunks_capped"):
        op.add_column("ingestion_jobs", sa.Column(name, sa.Integer(), nullable=True))


def downgrade() -> None:
    for name in ("chunks_capped", "chunks_keyword_only", "chunks_total"):
        op.drop_column("ingestion_jobs", name)
    op.drop_column("code_chunks", "keyword_only")
