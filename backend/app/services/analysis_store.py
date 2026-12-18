"""Saves and loads analysis findings. One row per (repo, kind): a re-run replaces it."""

from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Analysis, AnalysisKind


async def save_analysis(
    session: AsyncSession, repo_id: int, kind: AnalysisKind, findings: BaseModel
) -> None:
    """Insert or replace the findings, and commit nothing: the caller owns the transaction."""
    payload = findings.model_dump(mode="json")
    statement = insert(Analysis).values(repo_id=repo_id, kind=kind, findings=payload)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[Analysis.repo_id, Analysis.kind],
            set_={"findings": statement.excluded.findings, "created_at": func.now()},
        )
    )
