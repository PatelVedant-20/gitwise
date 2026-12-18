from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Analysis, AnalysisKind, FileNode, Repository, RepoStatus
from app.schemas.analysis import ComplexityReport
from app.services.complexity import MAX_FLAGGED, build_complexity_report, run_complexity_report


async def make_repo(session: AsyncSession, name: str = "n") -> Repository:
    repo = Repository(
        owner="o", name=name, default_branch="main", commit_sha="a" * 40, status=RepoStatus.READY
    )
    session.add(repo)
    await session.flush()
    return repo


def add_file(
    session: AsyncSession, repo: Repository, path: str, loc: int, complexity: int | None
) -> None:
    session.add(
        FileNode(repo_id=repo.id, path=path, language="python", loc=loc, complexity=complexity)
    )


async def test_empty_repository(db_session: AsyncSession) -> None:
    repo = await make_repo(db_session)
    report = await build_complexity_report(db_session, repo.id)
    assert (report.files_total, report.files_measured, report.flagged_total) == (0, 0, 0)
    assert report.max_ccn is None and report.average_max_ccn is None and report.flagged == []
    assert (report.thresholds.function_ccn, report.thresholds.file_lines) == (15, 500)


async def test_flags_ranking_and_aggregates(db_session: AsyncSession) -> None:
    repo = await make_repo(db_session)
    other = await make_repo(db_session, "other")
    add_file(db_session, other, "elsewhere.py", 9000, 99)  # Another repo never leaks in
    add_file(db_session, repo, "calm.py", 100, 15)  # At the limit: fine
    add_file(db_session, repo, "tangled.py", 100, 16)
    add_file(db_session, repo, "worst.py", 50, 40)
    add_file(db_session, repo, "huge.py", 501, 2)
    add_file(db_session, repo, "huge_and_tangled.py", 800, 16)
    add_file(db_session, repo, "limit.py", 500, 3)  # 500 lines: fine
    add_file(db_session, repo, "README.md", 900, None)  # Unmeasured but large
    add_file(db_session, repo, "empty.py", 0, 0)
    await db_session.flush()

    report = await build_complexity_report(db_session, repo.id)
    assert [(f.path, f.max_ccn, f.reasons) for f in report.flagged] == [
        ("worst.py", 40, ["complex_function"]),
        ("huge_and_tangled.py", 16, ["complex_function", "large_file"]),
        ("tangled.py", 16, ["complex_function"]),
        ("huge.py", 2, ["large_file"]),
        ("README.md", None, ["large_file"]),  # Unmeasured files sort last
    ]
    assert report.flagged_total == 5
    assert (report.files_total, report.files_measured, report.max_ccn) == (8, 7, 40)
    assert report.average_max_ccn == round((15 + 16 + 40 + 2 + 16 + 3 + 0) / 7, 2)


async def test_the_flagged_list_is_capped_but_the_total_is_not(db_session: AsyncSession) -> None:
    repo = await make_repo(db_session)
    for i in range(MAX_FLAGGED + 25):
        add_file(db_session, repo, f"f{i:03d}.py", 10, 16 + i)
    await db_session.flush()
    report = await build_complexity_report(db_session, repo.id)
    assert len(report.flagged) == MAX_FLAGGED and report.flagged_total == MAX_FLAGGED + 25
    assert report.flagged[0].max_ccn == 16 + MAX_FLAGGED + 24


async def test_run_saves_and_replaces_the_report(db_session: AsyncSession) -> None:
    repo = await make_repo(db_session)
    add_file(db_session, repo, "a.py", 10, 20)
    await db_session.flush()
    await run_complexity_report(db_session, repo.id)

    file = await db_session.scalar(select(FileNode).where(FileNode.path == "a.py"))
    assert file is not None
    file.complexity = 3
    await db_session.flush()
    await run_complexity_report(db_session, repo.id)

    rows = list(await db_session.scalars(select(Analysis).where(Analysis.repo_id == repo.id)))
    assert [r.kind for r in rows] == [AnalysisKind.COMPLEXITY]
    await db_session.refresh(rows[0])
    assert ComplexityReport.model_validate(rows[0].findings).flagged_total == 0
