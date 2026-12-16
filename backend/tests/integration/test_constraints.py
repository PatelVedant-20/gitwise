"""The database rejects bad rows."""

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from app.models import (
    Analysis,
    AnalysisKind,
    CodeChunk,
    DependencyEdge,
    FileNode,
    IngestionJob,
    Repository,
)


async def assert_rejected(session: AsyncSession, row: Base, constraint: str) -> None:
    # The savepoint keeps the session usable after the failure.
    with pytest.raises(IntegrityError, match=constraint):
        async with session.begin_nested():
            session.add(row)


def chunk(repo: Repository, file_id: int, start_line: int = 1, end_line: int = 1) -> CodeChunk:
    return CodeChunk(
        repo_id=repo.id,
        file_id=file_id,
        path="app/main.py",
        start_line=start_line,
        end_line=end_line,
        kind="window",
        content="x",
    )


async def test_repository_is_unique_per_commit(db_session: AsyncSession, repo: Repository) -> None:
    duplicate = Repository(
        owner=repo.owner, name=repo.name, default_branch="main", commit_sha=repo.commit_sha
    )
    await assert_rejected(db_session, duplicate, "uq_repositories_owner")


@pytest.mark.parametrize("progress", [-1, 101])
async def test_job_progress_must_be_a_percentage(
    db_session: AsyncSession, repo: Repository, progress: int
) -> None:
    job = IngestionJob(repo_id=repo.id, progress=progress)
    await assert_rejected(db_session, job, "ck_ingestion_jobs_progress_range")


async def test_chunk_line_numbers_are_checked(
    db_session: AsyncSession, repo: Repository, file_node: FileNode
) -> None:
    await assert_rejected(
        db_session,
        chunk(repo, file_node.id, start_line=0),
        "ck_code_chunks_start_line_positive",
    )
    await assert_rejected(
        db_session,
        chunk(repo, file_node.id, start_line=5, end_line=4),
        "ck_code_chunks_line_order",
    )


async def test_chunk_needs_an_existing_file(db_session: AsyncSession, repo: Repository) -> None:
    await assert_rejected(db_session, chunk(repo, -1), "fk_code_chunks_file_id_file_nodes")


async def test_edge_needs_exactly_one_target(db_session: AsyncSession, file_node: FileNode) -> None:
    both = DependencyEdge(source_id=file_node.id, target_id=file_node.id, external_pkg="x")
    neither = DependencyEdge(source_id=file_node.id)
    await assert_rejected(db_session, both, "ck_dependency_edges_target_xor_external")
    await assert_rejected(db_session, neither, "ck_dependency_edges_target_xor_external")


async def test_file_path_and_analysis_kind_are_unique_per_repository(
    db_session: AsyncSession, repo: Repository, file_node: FileNode
) -> None:
    db_session.add(Analysis(repo_id=repo.id, kind=AnalysisKind.RISK, findings={}))
    await db_session.flush()

    await assert_rejected(
        db_session, FileNode(repo_id=repo.id, path=file_node.path), "uq_file_nodes_repo_id"
    )
    await assert_rejected(
        db_session,
        Analysis(repo_id=repo.id, kind=AnalysisKind.RISK, findings={}),
        "uq_analyses_repo_id",
    )
