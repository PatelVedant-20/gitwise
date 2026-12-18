"""Builds the complexity report from the metrics stored on `file_nodes`.

The numbers are measured once, while a repository is parsed (the files are only on disk
then). The report itself is a cheap database query, so it can be rebuilt at any time.
"""

from typing import Literal, cast

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.complexity import FILE_LINES_LIMIT, FUNCTION_CCN_LIMIT, flag_reasons
from app.models import AnalysisKind, FileNode
from app.schemas.analysis import ComplexityReport, ComplexityThresholds, FlaggedFile
from app.services.analysis_store import save_analysis

MAX_FLAGGED = 100

_Reason = Literal["complex_function", "large_file"]


async def build_complexity_report(session: AsyncSession, repo_id: int) -> ComplexityReport:
    mine = FileNode.repo_id == repo_id
    flagged_filter = or_(FileNode.complexity > FUNCTION_CCN_LIMIT, FileNode.loc > FILE_LINES_LIMIT)

    totals = (
        await session.execute(
            select(
                func.count(),
                func.count(FileNode.complexity),
                func.max(FileNode.complexity),
                func.avg(FileNode.complexity),
            ).where(mine)
        )
    ).one()
    flagged_total = await session.scalar(select(func.count()).where(mine, flagged_filter)) or 0
    rows = (
        await session.execute(
            select(FileNode.path, FileNode.loc, FileNode.complexity)
            .where(mine, flagged_filter)
            .order_by(FileNode.complexity.desc().nulls_last(), FileNode.loc.desc(), FileNode.path)
            .limit(MAX_FLAGGED)
        )
    ).all()

    files_total, files_measured, max_ccn, average = totals
    return ComplexityReport(
        thresholds=ComplexityThresholds(
            function_ccn=FUNCTION_CCN_LIMIT, file_lines=FILE_LINES_LIMIT
        ),
        files_total=files_total,
        files_measured=files_measured,
        max_ccn=max_ccn,
        average_max_ccn=round(float(average), 2) if average is not None else None,
        flagged_total=flagged_total,
        flagged=[
            FlaggedFile(
                path=path,
                loc=loc,
                max_ccn=ccn,
                reasons=cast("list[_Reason]", flag_reasons(ccn, loc)),
            )
            for path, loc, ccn in rows
        ],
    )


async def run_complexity_report(session: AsyncSession, repo_id: int) -> ComplexityReport:
    report = await build_complexity_report(session, repo_id)
    await save_analysis(session, repo_id, AnalysisKind.COMPLEXITY, report)
    await session.commit()
    return report
