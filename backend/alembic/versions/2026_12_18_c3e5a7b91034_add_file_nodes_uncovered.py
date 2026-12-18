"""add file_nodes.uncovered

Lines that hold code but belong to no chunk (a class's closing brace, a lone `)`), as
[[line, text], ...]. With the chunks they rebuild the whole file for the file viewer.

Revision ID: c3e5a7b91034
Revises: b2d4f6a81023
Create Date: 2026-12-18 18:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c3e5a7b91034"
down_revision: str | Sequence[str] | None = "b2d4f6a81023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "file_nodes",
        sa.Column("uncovered", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("file_nodes", "uncovered")
