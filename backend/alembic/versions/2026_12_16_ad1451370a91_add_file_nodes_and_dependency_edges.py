"""add file nodes and dependency edges

Revision ID: ad1451370a91
Revises: 1c267d1b1eda
Create Date: 2026-12-16 22:21:12.226443
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "ad1451370a91"
down_revision: str | Sequence[str] | None = "1c267d1b1eda"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "file_nodes",
        sa.Column("id", sa.Integer(), sa.Identity(), nullable=False),
        sa.Column("repo_id", sa.Integer(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("language", sa.String(length=32), nullable=True),
        sa.Column("loc", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("complexity", sa.Integer(), nullable=True),
        sa.Column("churn", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["repo_id"],
            ["repositories.id"],
            name=op.f("fk_file_nodes_repo_id_repositories"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_file_nodes")),
        sa.UniqueConstraint("repo_id", "path", name=op.f("uq_file_nodes_repo_id")),
    )
    op.create_table(
        "dependency_edges",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("external_pkg", sa.String(length=255), nullable=True),
        sa.Column("kind", sa.String(length=32), server_default="import", nullable=False),
        sa.CheckConstraint(
            "num_nonnulls(target_id, external_pkg) = 1",
            name=op.f("ck_dependency_edges_target_xor_external"),
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["file_nodes.id"],
            name=op.f("fk_dependency_edges_source_id_file_nodes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_id"],
            ["file_nodes.id"],
            name=op.f("fk_dependency_edges_target_id_file_nodes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dependency_edges")),
    )
    op.create_foreign_key(
        op.f("fk_code_chunks_file_id_file_nodes"),
        "code_chunks",
        "file_nodes",
        ["file_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_code_chunks_file_id_file_nodes"), "code_chunks", type_="foreignkey")
    op.drop_table("dependency_edges")
    op.drop_table("file_nodes")
