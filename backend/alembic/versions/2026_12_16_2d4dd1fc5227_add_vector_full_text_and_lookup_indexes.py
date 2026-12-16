"""add vector full text and lookup indexes

Revision ID: 2d4dd1fc5227
Revises: f9d52d7a24a1
Create Date: 2026-12-16 22:37:10.621089
"""

from collections.abc import Sequence

from alembic import op

revision: str = "2d4dd1fc5227"
down_revision: str | Sequence[str] | None = "f9d52d7a24a1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Btree lookup indexes as (name, table, column). file_nodes (repo_id, path) and
# analyses (repo_id, kind) are absent because unique constraints provide them.
LOOKUP_INDEXES = [
    ("ix_code_chunks_repo_id", "code_chunks", "repo_id"),
    ("ix_code_chunks_file_id", "code_chunks", "file_id"),
    ("ix_dependency_edges_source_id", "dependency_edges", "source_id"),
    ("ix_dependency_edges_target_id", "dependency_edges", "target_id"),
    ("ix_chat_sessions_user_id", "chat_sessions", "user_id"),
    ("ix_chat_sessions_repo_id", "chat_sessions", "repo_id"),
    ("ix_chat_messages_session_id", "chat_messages", "session_id"),
]


def upgrade() -> None:
    op.create_index(
        "ix_code_chunks_embedding",
        "code_chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_with={"m": 16, "ef_construction": 64},
    )
    op.create_index("ix_code_chunks_tsv", "code_chunks", ["tsv"], postgresql_using="gin")
    for name, table, column in LOOKUP_INDEXES:
        op.create_index(name, table, [column])


def downgrade() -> None:
    for name, table, _column in reversed(LOOKUP_INDEXES):
        op.drop_index(name, table_name=table)
    op.drop_index("ix_code_chunks_tsv", table_name="code_chunks")
    op.drop_index("ix_code_chunks_embedding", table_name="code_chunks")
