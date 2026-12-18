"""Builds the hotspot report from stored commit insights and stored complexity.

Needs no network: the commit history was read by `services/history.py` and complexity was
measured while the repository was parsed. If history was never analysed the report says so
instead of guessing.
"""

from typing import cast

from sqlalchemy import Table, bindparam, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.commits import CHURN_WINDOW_DAYS
from app.analysis.hotspots import FileSignal, score_hotspots
from app.models import Analysis, AnalysisKind, FileNode
from app.schemas.analysis import CommitInsights, HotspotReport
from app.services.analysis_store import save_analysis


async def load_commit_insights(session: AsyncSession, repo_id: int) -> CommitInsights | None:
    findings = await session.scalar(
        select(Analysis.findings).where(
            Analysis.repo_id == repo_id, Analysis.kind == AnalysisKind.COMMIT_INSIGHTS
        )
    )
    return CommitInsights.model_validate(findings) if findings is not None else None


async def apply_churn(session: AsyncSession, repo_id: int, churn: dict[str, int]) -> None:
    """Store churn on file_nodes: every file gets a number, 0 if it was not touched.

    Paths in `churn` that are not in this snapshot (deleted or renamed since) are ignored.
    """
    # Core statements on the table, not the ORM: this is plain SQL and needs no object refresh.
    table = cast("Table", FileNode.__table__)
    await session.execute(update(table).where(table.c.repo_id == repo_id).values(churn=0))
    if churn:
        await session.execute(
            update(table)
            .where(table.c.repo_id == repo_id, table.c.path == bindparam("file_path"))
            .values(churn=bindparam("file_churn")),
            [{"file_path": path, "file_churn": count} for path, count in churn.items()],
        )


async def build_hotspot_report(
    session: AsyncSession, repo_id: int, insights: CommitInsights | None = None
) -> HotspotReport:
    """Read-only: scores the stored complexity against the stored churn."""
    insights = insights or await load_commit_insights(session, repo_id)
    if insights is None:
        return HotspotReport(
            churn_window_days=CHURN_WINDOW_DAYS,
            churn_available=False,
            sampled_commits=0,
            partial=True,
            hotspots=[],
        )
    rows = (
        await session.execute(
            select(FileNode.path, FileNode.complexity).where(FileNode.repo_id == repo_id)
        )
    ).all()
    return HotspotReport(
        churn_window_days=insights.churn_window_days,
        churn_available=True,
        sampled_commits=insights.sampled_commits,
        partial=insights.partial,
        hotspots=score_hotspots(
            FileSignal(path, insights.file_churn.get(path, 0), ccn) for path, ccn in rows
        ),
    )


async def run_hotspots(session: AsyncSession, repo_id: int) -> HotspotReport:
    """Score the files, store the report and copy each file's churn onto `file_nodes`."""
    insights = await load_commit_insights(session, repo_id)
    report = await build_hotspot_report(session, repo_id, insights)
    if insights is not None:
        await apply_churn(session, repo_id, insights.file_churn)
    await save_analysis(session, repo_id, AnalysisKind.HOTSPOTS, report)
    await session.commit()
    return report
