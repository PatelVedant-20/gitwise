"""index the parts of dotted identifiers and paths in code_chunks.tsv

The `simple` text search parser reads `bcrypt.hash` and `app/auth.py` as one token each, so
searching `hash` or `auth` missed them. The new expression indexes the text as written and
again with `.`, `/`, `:` and `-` turned into spaces.

Postgres 16 cannot change a generated column's expression in place, so the column and its GIN
index are dropped and added again. Adding a stored generated column rewrites the table, which
is also the backfill: every existing row gets its new tsv with no separate step. The rewrite
holds an exclusive lock on code_chunks, so run it while no import is running.

Revision ID: h8d0f2a36589
Revises: g7c9e1f25478
Create Date: 2026-12-22 10:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "h8d0f2a36589"
down_revision: str | Sequence[str] | None = "g7c9e1f25478"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TEXT = "coalesce(symbol,'') || ' ' || path || ' ' || content"
NEW = f"to_tsvector('simple', {_TEXT} || ' ' || regexp_replace({_TEXT}, '[./:-]+', ' ', 'g'))"
OLD = f"to_tsvector('simple', {_TEXT})"


def _replace(expression: str) -> None:
    op.execute("DROP INDEX ix_code_chunks_tsv")
    op.execute("ALTER TABLE code_chunks DROP COLUMN tsv")
    op.execute(
        f"ALTER TABLE code_chunks ADD COLUMN tsv tsvector GENERATED ALWAYS AS ({expression}) STORED"
    )
    op.execute("CREATE INDEX ix_code_chunks_tsv ON code_chunks USING gin (tsv)")


def upgrade() -> None:
    _replace(NEW)


def downgrade() -> None:
    _replace(OLD)
