"""add ingestion_jobs.error_code

Revision ID: b2d4f6a81023
Revises: a1c3e5f70912
Create Date: 2026-12-18 14:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b2d4f6a81023"
down_revision: str | Sequence[str] | None = "a1c3e5f70912"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ingestion_jobs", sa.Column("error_code", sa.String(length=64), nullable=True))
    # Errors stored before this migration were raw exception text. Replace them.
    op.execute(
        "UPDATE ingestion_jobs SET error_code = 'internal_error', "
        "error = 'Indexing failed unexpectedly. Please try again.' "
        "WHERE stage = 'failed' AND error_code IS NULL"
    )


def downgrade() -> None:
    op.drop_column("ingestion_jobs", "error_code")
