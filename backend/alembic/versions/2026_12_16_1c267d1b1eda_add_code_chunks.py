"""add code chunks

Revision ID: 1c267d1b1eda
Revises: 1b23ff1ea80f
Create Date: 2026-12-16 22:09:00.301668
"""

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "1c267d1b1eda"
down_revision: str | Sequence[str] | None = "1b23ff1ea80f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The vector column type must exist before the table is created.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "code_chunks",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("repo_id", sa.Integer(), nullable=False),
        sa.Column("file_id", sa.Integer(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("symbol", sa.Text(), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(768), nullable=True),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "to_tsvector('simple', coalesce(symbol,'') || ' ' || path || ' ' || content)",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.CheckConstraint("end_line >= start_line", name=op.f("ck_code_chunks_line_order")),
        sa.CheckConstraint("start_line >= 1", name=op.f("ck_code_chunks_start_line_positive")),
        sa.ForeignKeyConstraint(
            ["repo_id"],
            ["repositories.id"],
            name=op.f("fk_code_chunks_repo_id_repositories"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_code_chunks")),
    )


def downgrade() -> None:
    op.drop_table("code_chunks")
    # This migration created the extension and nothing earlier uses it, so remove
    # it too. Without CASCADE this fails, rather than dropping data, if something
    # else has come to depend on it.
    op.execute("DROP EXTENSION IF EXISTS vector")
