from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.commits import CHURN_WINDOW_DAYS
from app.models import Analysis, AnalysisKind, FileNode, Repository, RepoStatus
from app.schemas.analysis import CommitInsights, HotspotReport
from app.services.analysis_store import save_analysis
from app.services.hotspots import build_hotspot_report, run_hotspots


async def make_repo(session: AsyncSession, name: str = "n") -> Repository:
    repo = Repository(
        owner="o", name=name, default_branch="main", commit_sha="a" * 40, status=RepoStatus.READY
    )
    session.add(repo)
    await session.flush()
    return repo


def add_file(session: AsyncSession, repo: Repository, path: str, ccn: int | None) -> None:
    session.add(FileNode(repo_id=repo.id, path=path, language="python", loc=10, complexity=ccn))


def insights(churn: dict[str, int], *, partial: bool = False) -> CommitInsights:
    return CommitInsights(
        window_weeks=12,
        weekly=[],
        total_commits=sum(churn.values()),
        last_activity=None,
        folders=[],
        file_churn=churn,
        churn_window_days=CHURN_WINDOW_DAYS,
        sampled_commits=7,
        partial=partial,
    )


async def test_without_commit_history_the_report_says_so(db_session: AsyncSession) -> None:
    repo = await make_repo(db_session)
    add_file(db_session, repo, "a.py", 30)
    await db_session.flush()
    report = await build_hotspot_report(db_session, repo.id)
    assert report.churn_available is False and report.hotspots == []
    assert report.sampled_commits == 0 and report.partial is True


async def test_scores_files_that_exist_and_ignores_stale_paths(db_session: AsyncSession) -> None:
    repo = await make_repo(db_session)
    add_file(db_session, repo, "app/service.py", 23)
    add_file(db_session, repo, "app/utils.py", 1)
    add_file(db_session, repo, "app/frozen.py", 40)
    add_file(db_session, repo, "README.md", None)
    await db_session.flush()
    stored = insights(
        {"app/service.py": 8, "app/utils.py": 2, "README.md": 9, "deleted_since.py": 50},
        partial=True,
    )
    await save_analysis(db_session, repo.id, AnalysisKind.COMMIT_INSIGHTS, stored)

    report = await build_hotspot_report(db_session, repo.id)
    assert report.churn_available and report.partial and report.sampled_commits == 7
    # README has the most churn (9) but no measured complexity; frozen.py never changed.
    assert [(h.path, h.churn, h.max_ccn) for h in report.hotspots] == [
        ("app/service.py", 8, 23),
        ("app/utils.py", 2, 1),
    ]
    assert report.hotspots[0].churn_norm == round(8 / 9, 4)
    assert report.hotspots[0].complexity_norm == round(23 / 40, 4)


async def test_run_stores_the_report_and_writes_churn_to_file_nodes(
    db_session: AsyncSession,
) -> None:
    repo = await make_repo(db_session)
    other = await make_repo(db_session, "other")
    repo_id, other_id = repo.id, other.id
    add_file(db_session, repo, "a.py", 20)
    add_file(db_session, repo, "b.py", 5)
    add_file(db_session, repo, "c.py", 5)
    add_file(db_session, other, "a.py", 20)  # Same path in another repo stays untouched
    await db_session.flush()
    await save_analysis(
        db_session, repo.id, AnalysisKind.COMMIT_INSIGHTS, insights({"a.py": 4, "b.py": 2})
    )

    report = await run_hotspots(db_session, repo.id)
    assert [h.path for h in report.hotspots] == ["a.py", "b.py"]

    churn = {(n.repo_id, n.path): n.churn for n in await db_session.scalars(select(FileNode))}
    assert churn[(repo_id, "a.py")] == 4 and churn[(repo_id, "b.py")] == 2
    assert churn[(repo_id, "c.py")] == 0  # In the snapshot but never touched
    assert churn[(other_id, "a.py")] is None

    row = await db_session.scalar(
        select(Analysis).where(Analysis.repo_id == repo_id, Analysis.kind == AnalysisKind.HOTSPOTS)
    )
    assert row is not None
    assert HotspotReport.model_validate(row.findings).hotspots[0].score == 1.0


async def test_a_rerun_resets_churn_that_no_longer_applies(db_session: AsyncSession) -> None:
    repo = await make_repo(db_session)
    repo_id = repo.id
    add_file(db_session, repo, "a.py", 9)
    add_file(db_session, repo, "b.py", 9)
    await db_session.flush()
    await save_analysis(
        db_session, repo.id, AnalysisKind.COMMIT_INSIGHTS, insights({"a.py": 3, "b.py": 3})
    )
    await run_hotspots(db_session, repo.id)
    await save_analysis(db_session, repo.id, AnalysisKind.COMMIT_INSIGHTS, insights({"a.py": 1}))
    report = await run_hotspots(db_session, repo.id)

    assert [h.path for h in report.hotspots] == ["a.py"]
    db_session.expire_all()
    nodes = {n.path: n.churn for n in await db_session.scalars(select(FileNode))}
    assert nodes["a.py"] == 1 and nodes["b.py"] == 0
    rows = list(await db_session.scalars(select(Analysis).where(Analysis.repo_id == repo_id)))
    assert sorted(r.kind for r in rows) == [AnalysisKind.COMMIT_INSIGHTS, AnalysisKind.HOTSPOTS]
