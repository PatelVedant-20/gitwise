"""Turns a list of commits into the numbers the history view shows. Pure: no I/O, no clock.

`now` is always passed in, so the same input gives the same answer in tests and in production.
"""

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from app.schemas.analysis import CommitInsights, Contributor, FolderActivity, WeeklyCommits

WINDOW_WEEKS = 12
CHURN_WINDOW_DAYS = 182  # about six months
ROOT_FOLDER = "(root)"
TOP_CONTRIBUTORS = 3
MAX_CHURN_FILES = 1000
UNKNOWN_AUTHOR = "unknown"


@dataclass(frozen=True)
class CommitRecord:
    sha: str
    author: str | None
    committed_at: datetime
    # None means the changed files were not read (a merge, or the sampling limit was hit).
    files: tuple[str, ...] | None = None


def week_start(moment: datetime | date) -> date:
    """The Monday of the week containing `moment`."""
    day = moment.astimezone(UTC).date() if isinstance(moment, datetime) else moment
    return day - timedelta(days=day.weekday())


def top_folder(path: str) -> str:
    head, sep, _ = path.strip("/").partition("/")
    return head if sep else ROOT_FOLDER


def weekly_counts(
    commits: Iterable[CommitRecord], now: datetime, weeks: int = WINDOW_WEEKS
) -> list[WeeklyCommits]:
    """Commits per week for the `weeks` weeks ending with the current one, oldest first."""
    current = week_start(now)
    starts = [current - timedelta(weeks=offset) for offset in range(weeks - 1, -1, -1)]
    counts: Counter[date] = Counter()
    for commit in commits:
        start = week_start(commit.committed_at)
        if start in starts and commit.committed_at <= now:
            counts[start] += 1
    return [WeeklyCommits(week_start=start, commits=counts[start]) for start in starts]


def folder_activity(commits: Iterable[CommitRecord]) -> list[FolderActivity]:
    """Who works where. A commit counts once per folder, however many files it touches there."""
    per_folder: dict[str, Counter[str]] = {}
    for commit in commits:
        if commit.files is None:
            continue
        author = commit.author or UNKNOWN_AUTHOR
        for folder in {top_folder(path) for path in commit.files}:
            per_folder.setdefault(folder, Counter())[author] += 1
    result = [
        FolderActivity(
            folder=folder,
            commits=sum(counter.values()),
            contributors=[
                Contributor(login=login, commits=count)
                # Ties break on the name so the order never depends on input order.
                for login, count in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[
                    :TOP_CONTRIBUTORS
                ]
            ],
        )
        for folder, counter in per_folder.items()
    ]
    return sorted(result, key=lambda f: (-f.commits, f.folder))


def file_churn(
    commits: Iterable[CommitRecord], now: datetime, days: int = CHURN_WINDOW_DAYS
) -> dict[str, int]:
    """Commits touching each file in the last `days` days, busiest files first and capped."""
    cutoff = now - timedelta(days=days)
    counter: Counter[str] = Counter()
    for commit in commits:
        if commit.files is None or not cutoff <= commit.committed_at <= now:
            continue
        counter.update(set(commit.files))
    busiest = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_CHURN_FILES]
    return dict(busiest)


def summarize_history(
    commits: Sequence[CommitRecord],
    now: datetime,
    *,
    last_activity: datetime | None = None,
    partial: bool = False,
) -> CommitInsights:
    """Build the stored findings.

    `last_activity` is the newest commit overall; it can be older than the window, in
    which case `commits` is empty but the repo is not unknown.
    """
    weekly = weekly_counts(commits, now)
    newest = max((c.committed_at for c in commits), default=None)
    if last_activity is not None and (newest is None or last_activity > newest):
        newest = last_activity
    return CommitInsights(
        window_weeks=WINDOW_WEEKS,
        weekly=weekly,
        total_commits=sum(w.commits for w in weekly),
        last_activity=newest,
        folders=folder_activity(commits),
        file_churn=file_churn(commits, now),
        churn_window_days=CHURN_WINDOW_DAYS,
        sampled_commits=sum(1 for c in commits if c.files is not None),
        partial=partial,
    )
