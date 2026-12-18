"""History analysis end to end: mocked GitHub, real database."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.models import Analysis, AnalysisKind, Repository, RepoStatus
from app.schemas.analysis import CommitInsights
from app.services.github import GitHubClient, build_http_client
from app.services.history import collect_commit_insights, run_commit_insights

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
SHA = "a" * 40
URL = "https://api.github.com/repos/o/n/commits"


def sha_of(n: int) -> str:
    return f"{n:040x}"


def item(n: int, hours_ago: float, login: str = "ana", parents: int = 1) -> dict[str, object]:
    when = (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "sha": sha_of(n),
        "commit": {"author": {"name": login, "date": when}, "committer": {"date": when}},
        "author": {"login": login},
        "parents": [{"sha": "p" * 40}] * parents,
    }


def mock_commit(n: int, *files: str) -> None:
    respx.get(f"{URL}/{sha_of(n)}").respond(json={"files": [{"filename": f} for f in files]})


@pytest.fixture
async def repo(db_session: AsyncSession) -> Repository:
    repo = Repository(
        owner="o", name="n", default_branch="main", commit_sha=SHA, status=RepoStatus.READY
    )
    db_session.add(repo)
    await db_session.flush()
    return repo


def github() -> GitHubClient:
    return GitHubClient(build_http_client(Settings(github_token="")))  # type: ignore[arg-type]


def settings(**overrides: int) -> Settings:
    return Settings(**overrides)  # type: ignore[arg-type]


@respx.mock
async def test_collects_weekly_counts_folders_and_churn(repo: Repository) -> None:
    respx.get(URL).respond(
        json=[
            item(1, 2, "ana"),
            item(2, 30, "ben"),
            item(3, 50, "ana"),
            item(4, 60, "ana", parents=2),  # A merge: counted weekly, files never read
        ]
    )
    mock_commit(1, "app/a.py", "web/x.ts")
    mock_commit(2, "app/a.py")
    mock_commit(3, "README.md")
    insights = await collect_commit_insights(github(), repo, settings(), NOW)

    assert insights.total_commits == 4
    assert insights.sampled_commits == 3 and not insights.partial
    assert insights.last_activity == NOW - timedelta(hours=2)
    assert insights.file_churn == {"app/a.py": 2, "README.md": 1, "web/x.ts": 1}
    folders = {f.folder: f for f in insights.folders}
    assert [(c.login, c.commits) for c in folders["app"].contributors] == [("ana", 1), ("ben", 1)]
    assert folders["(root)"].commits == 1 and folders["web"].commits == 1
    assert respx.calls.call_count == 4  # One listing and three commits: the merge is skipped


@respx.mock
async def test_the_detail_limit_reads_only_the_newest_commits(repo: Repository) -> None:
    respx.get(URL).respond(json=[item(n, n) for n in range(1, 6)])
    for n in (1, 2):
        mock_commit(n, f"app/{n}.py")
    insights = await collect_commit_insights(github(), repo, settings(commit_detail_limit=2), NOW)
    assert insights.total_commits == 5 and insights.sampled_commits == 2
    assert insights.partial  # The numbers for folders and churn are a sample
    assert set(insights.file_churn) == {"app/1.py", "app/2.py"}


@respx.mock
async def test_rate_limit_while_reading_files_keeps_the_listing(repo: Repository) -> None:
    respx.get(URL).respond(json=[item(1, 1), item(2, 2)])
    respx.get(f"{URL}/{sha_of(1)}").respond(403, headers={"x-ratelimit-remaining": "0"})
    respx.get(f"{URL}/{sha_of(2)}").respond(403, headers={"x-ratelimit-remaining": "0"})
    insights = await collect_commit_insights(github(), repo, settings(), NOW)
    assert insights.total_commits == 2 and insights.sampled_commits == 0
    assert insights.partial and insights.folders == []


@respx.mock
async def test_one_unreadable_commit_does_not_sink_the_analysis(repo: Repository) -> None:
    respx.get(URL).respond(json=[item(1, 1), item(2, 2)])
    respx.get(f"{URL}/{sha_of(1)}").respond(404)
    mock_commit(2, "app/b.py")
    insights = await collect_commit_insights(github(), repo, settings(), NOW)
    assert insights.sampled_commits == 1 and insights.partial
    assert insights.file_churn == {"app/b.py": 1}


@respx.mock
async def test_a_quiet_repo_still_reports_its_last_activity(repo: Repository) -> None:
    old = 24 * 400
    route = respx.get(URL).mock(
        side_effect=[
            httpx.Response(200, json=[]),  # Nothing in the window
            httpx.Response(200, json=[item(9, old)]),  # per_page=1 lookup
        ]
    )
    insights = await collect_commit_insights(github(), repo, settings(), NOW)
    assert insights.total_commits == 0 and not insights.partial
    assert insights.last_activity == NOW - timedelta(hours=old)
    assert route.calls[1].request.url.params["per_page"] == "1"


@respx.mock
async def test_listing_errors_fail_the_analysis_with_a_safe_code(repo: Repository) -> None:
    respx.get(URL).respond(404)
    with pytest.raises(AppError) as caught:
        await collect_commit_insights(github(), repo, settings(), NOW)
    assert caught.value.code == "repo_not_found"


@respx.mock
async def test_findings_are_saved_and_a_rerun_replaces_them(
    db_session: AsyncSession, repo: Repository
) -> None:
    respx.get(URL).respond(json=[item(1, 1)])
    mock_commit(1, "app/a.py")
    await run_commit_insights(db_session, github(), repo, settings(), NOW)

    row = await db_session.scalar(select(Analysis).where(Analysis.repo_id == repo.id))
    assert row is not None and row.kind == AnalysisKind.COMMIT_INSIGHTS
    stored = CommitInsights.model_validate(row.findings)  # The stored JSON is the schema
    assert stored.total_commits == 1 and stored.file_churn == {"app/a.py": 1}

    respx.get(URL).respond(json=[item(1, 1), item(2, 2)])
    mock_commit(2, "app/b.py")
    await run_commit_insights(db_session, github(), repo, settings(), NOW)
    rows = list(await db_session.scalars(select(Analysis).where(Analysis.repo_id == repo.id)))
    assert len(rows) == 1  # Replaced, not duplicated
    await db_session.refresh(rows[0])
    assert CommitInsights.model_validate(rows[0].findings).total_commits == 2
