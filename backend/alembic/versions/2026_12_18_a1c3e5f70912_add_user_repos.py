"""add user_repos

Revision ID: a1c3e5f70912
Revises: 2d4dd1fc5227
Create Date: 2026-12-18 14:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a1c3e5f70912"
down_revision: str | Sequence[str] | None = "2d4dd1fc5227"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_repos",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("repo_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_repos_user_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["repo_id"],
            ["repositories.id"],
            name=op.f("fk_user_repos_repo_id_repositories"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "repo_id", name=op.f("pk_user_repos")),
    )
    op.create_index("ix_user_repos_repo_id", "user_repos", ["repo_id"])

    # Everyone who owned a repository until now keeps it.
    op.execute(
        "INSERT INTO user_repos (user_id, repo_id, created_at) "
        "SELECT user_id, id, created_at FROM repositories WHERE user_id IS NOT NULL"
    )

    # The shared row must outlive the user who happened to import it first.
    op.drop_constraint("fk_repositories_user_id_users", "repositories", type_="foreignkey")
    op.create_foreign_key(
        "fk_repositories_user_id_users",
        "repositories",
        "users",
        ["user_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_repositories_user_id_users", "repositories", type_="foreignkey")
    op.create_foreign_key(
        "fk_repositories_user_id_users",
        "repositories",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_index("ix_user_repos_repo_id", table_name="user_repos")
    op.drop_table("user_repos")
