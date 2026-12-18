"""Reads a repository's commit history from GitHub and stores the insights.

All numbers come from `app.analysis.commits`; this module only fetches and saves. Reading
each commit's files costs one request, so only the most recent COMMIT_DETAIL_LIMIT commits
are read and the result says so (`sampled_commits`, `partial`).
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.commits import (
    CHURN_WINDOW_DAYS,
    WINDOW_WEEKS,
    CommitRecord,
    summarize_history,
)
from app.core.config import Settings
from app.core.errors import AppError
from app.models import AnalysisKind, Repository
from app.schemas.analysis import CommitInsights
from app.services.analysis_store import save_analysis
from app.services.github import CommitSummary, GitHubClient

logger = logging.getLogger("app.history")

DETAIL_CONCURRENCY = 5


async def collect_commit_insights(
    github: GitHubClient, repo: Repository, settings: Settings, now: datetime | None = None
) -> CommitInsights:
    now = now or datetime.now(UTC)
    # The churn window (6 months) is longer than the weekly window (12 weeks).
    since = now - timedelta(days=max(CHURN_WINDOW_DAYS, WINDOW_WEEKS * 7))
    listing = await github.list_commits(
        repo.owner,
        repo.name,
        repo.commit_sha,
        since=since,
        max_pages=settings.commit_history_pages,
    )
    last_activity = None
    if not listing.commits:
        # Quiet repo: the weekly chart is empty, but "last active" should still be known.
        last_activity = await github.get_latest_commit_date(repo.owner, repo.name, repo.commit_sha)

    # Merges repeat their parents' changes, so their files are not read.
    to_read = [c for c in listing.commits if not c.is_merge][: settings.commit_detail_limit]
    files, throttled = await _read_files(github, repo, to_read)

    records = [
        CommitRecord(
            sha=c.sha, author=c.author, committed_at=c.committed_at, files=files.get(c.sha)
        )
        for c in listing.commits
    ]
    unread = len([c for c in listing.commits if not c.is_merge]) - len(files)
    return summarize_history(
        records,
        now,
        last_activity=last_activity,
        partial=listing.truncated or throttled or unread > 0,
    )


async def _read_files(
    github: GitHubClient, repo: Repository, commits: list[CommitSummary]
) -> tuple[dict[str, tuple[str, ...]], bool]:
    """Changed files per commit. Stops asking once GitHub rate limits, keeping what it has."""
    results: dict[str, tuple[str, ...]] = {}
    semaphore = asyncio.Semaphore(DETAIL_CONCURRENCY)
    throttled = False

    async def read(commit: CommitSummary) -> None:
        nonlocal throttled
        if throttled:
            return
        async with semaphore:
            if throttled:
                return
            try:
                paths = await github.get_commit_files(repo.owner, repo.name, commit.sha)
            except AppError as exc:
                if exc.code == "github_rate_limited":
                    throttled = True
                    return
                # One bad commit must not sink the analysis.
                logger.warning("could not read commit", extra={"sha": commit.sha, "code": exc.code})
                return
            results[commit.sha] = tuple(paths)

    await asyncio.gather(*(read(commit) for commit in commits))
    return results, throttled


async def run_commit_insights(
    session: AsyncSession,
    github: GitHubClient,
    repo: Repository,
    settings: Settings,
    now: datetime | None = None,
) -> CommitInsights:
    insights = await collect_commit_insights(github, repo, settings, now)
    await save_analysis(session, repo.id, AnalysisKind.COMMIT_INSIGHTS, insights)
    return insights
