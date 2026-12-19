"""add code_chunks.content_hash and embedding_model

A SHA-256 of the exact embedded text and the name of the model that embedded it, so a chunk
with identical text can reuse the vector instead of asking the provider again. Existing rows
keep NULL in both and are simply never reused; nothing about them changes.

Revision ID: f6b8d0e14367
Revises: e5a7c9d03256
Create Date: 2026-12-20 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f6b8d0e14367"
down_revision: str | Sequence[str] | None = "e5a7c9d03256"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("code_chunks", sa.Column("embedding_model", sa.String(128), nullable=True))
    op.add_column("code_chunks", sa.Column("content_hash", sa.String(64), nullable=True))
    op.create_index(
        "ix_code_chunks_reuse",
        "code_chunks",
        ["embedding_model", "content_hash"],
        postgresql_where=sa.text("embedding IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_code_chunks_reuse", table_name="code_chunks")
    op.drop_column("code_chunks", "content_hash")
    op.drop_column("code_chunks", "embedding_model")
