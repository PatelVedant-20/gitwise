"""Known answers for the commit history numbers. `now` is fixed, so nothing depends on today."""

from datetime import UTC, date, datetime, timedelta, timezone

from app.analysis.commits import (
    CommitRecord,
    file_churn,
    folder_activity,
    summarize_history,
    top_folder,
    week_start,
    weekly_counts,
)

# A Wednesday. The current week starts Monday 2026-12-14.
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def commit(
    days_ago: float,
    author: str | None = "ana",
    files: tuple[str, ...] | None = (),
    sha: str = "x",
) -> CommitRecord:
    return CommitRecord(
        sha=sha, author=author, committed_at=NOW - timedelta(days=days_ago), files=files
    )


# ---- weeks -----------------------------------------------------------------------------


def test_week_starts_on_monday() -> None:
    assert week_start(datetime(2026, 12, 14, 0, 0, tzinfo=UTC)) == date(2026, 12, 14)  # Monday
    assert week_start(datetime(2026, 12, 20, 23, 59, tzinfo=UTC)) == date(2026, 12, 14)  # Sunday
    assert week_start(datetime(2026, 12, 21, 0, 0, tzinfo=UTC)) == date(2026, 12, 21)


def test_week_start_uses_utc_not_local_time() -> None:
    # 23:30 on Sunday in UTC-5 is already Monday in UTC.
    local = datetime(2026, 12, 20, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert week_start(local) == date(2026, 12, 21)


def test_weekly_counts_has_twelve_weeks_oldest_first() -> None:
    weeks = weekly_counts([], NOW)
    assert len(weeks) == 12
    assert weeks[-1].week_start == date(2026, 12, 14)
    assert weeks[0].week_start == date(2026, 12, 14) - timedelta(weeks=11)
    assert all(w.commits == 0 for w in weeks)
    assert [w.week_start for w in weeks] == sorted(w.week_start for w in weeks)


def test_weekly_counts_buckets_commits() -> None:
    # NOW is Wed 2026-12-16 12:00, so: 0.1 d = Wed 16th, 1 d = Tue 15th, 2 d = Mon 14th,
    # 9 d = Mon 7th, 10 d = Sun 6th (the week of Nov 30th), 30 d = Mon 16 Nov.
    commits = [commit(0.1), commit(1), commit(2), commit(9), commit(10), commit(30)]
    counts = {w.week_start: w.commits for w in weekly_counts(commits, NOW)}
    assert counts[date(2026, 12, 14)] == 3
    assert counts[date(2026, 12, 7)] == 1
    assert counts[date(2026, 11, 30)] == 1
    assert counts[date(2026, 11, 16)] == 1
    assert sum(counts.values()) == 6


def test_weekly_counts_ignores_commits_outside_the_window_and_in_the_future() -> None:
    commits = [commit(7 * 12 + 3), commit(-1), commit(1)]
    weeks = weekly_counts(commits, NOW)
    assert sum(w.commits for w in weeks) == 1


def test_the_oldest_week_is_included() -> None:
    oldest = date(2026, 12, 14) - timedelta(weeks=11)
    on_monday = datetime.combine(oldest, datetime.min.time(), tzinfo=UTC)
    before = on_monday - timedelta(seconds=1)
    records = [
        CommitRecord("a", "x", on_monday, ()),
        CommitRecord("b", "x", before, ()),
    ]
    weeks = weekly_counts(records, NOW)
    assert weeks[0].commits == 1 and sum(w.commits for w in weeks) == 1


# ---- folders ---------------------------------------------------------------------------


def test_top_folder() -> None:
    assert top_folder("app/models/user.py") == "app"
    assert top_folder("README.md") == "(root)"
    assert top_folder("/web/a.ts") == "web"


def test_folder_activity_ranks_contributors() -> None:
    commits = [
        commit(1, "ana", ("app/a.py",)),
        commit(2, "ana", ("app/b.py",)),
        commit(3, "ben", ("app/a.py", "web/x.ts")),
        commit(4, "cy", ("web/x.ts",)),
        commit(5, "ana", ("README.md",)),
    ]
    result = {f.folder: f for f in folder_activity(commits)}
    assert [(c.login, c.commits) for c in result["app"].contributors] == [("ana", 2), ("ben", 1)]
    assert result["app"].commits == 3
    assert [(c.login, c.commits) for c in result["web"].contributors] == [("ben", 1), ("cy", 1)]
    assert result["(root)"].commits == 1
    assert [f.folder for f in folder_activity(commits)] == ["app", "web", "(root)"]


def test_a_commit_counts_once_per_folder() -> None:
    result = folder_activity([commit(1, "ana", ("app/a.py", "app/b.py", "app/c/d.py"))])
    assert result[0].commits == 1 and result[0].contributors[0].commits == 1


def test_only_the_top_three_contributors_are_kept_and_ties_are_stable() -> None:
    authors = ["d", "c", "b", "a", "e"]
    commits = [commit(1, name, ("app/x.py",)) for name in authors]
    result = folder_activity(commits)[0]
    assert [c.login for c in result.contributors] == ["a", "b", "c"]
    assert folder_activity(list(reversed(commits))) == folder_activity(commits)


def test_unknown_authors_and_unread_commits() -> None:
    commits = [commit(1, None, ("app/x.py",)), commit(2, "ana", None)]
    result = folder_activity(commits)
    assert [(c.login, c.commits) for c in result[0].contributors] == [("unknown", 1)]


# ---- churn -----------------------------------------------------------------------------


def test_file_churn_counts_commits_per_file_inside_six_months() -> None:
    commits = [
        commit(1, files=("a.py", "b.py")),
        commit(40, files=("a.py",)),
        commit(100, files=("a.py", "c.py")),
        commit(190, files=("a.py",)),  # Older than 182 days
        commit(5, files=None),  # Not read
    ]
    assert file_churn(commits, NOW) == {"a.py": 3, "b.py": 1, "c.py": 1}


def test_file_churn_counts_a_file_once_per_commit() -> None:
    assert file_churn([commit(1, files=("a.py", "a.py"))], NOW) == {"a.py": 1}


def test_file_churn_is_capped_to_the_busiest_files() -> None:
    files = tuple(f"f{i:04d}.py" for i in range(1200))
    churn = file_churn([commit(1, files=files), commit(2, files=("f0007.py",))], NOW)
    assert len(churn) == 1000
    assert churn["f0007.py"] == 2 and next(iter(churn)) == "f0007.py"


# ---- the whole summary -----------------------------------------------------------------


def test_summary_of_an_empty_history() -> None:
    summary = summarize_history([], NOW)
    assert summary.total_commits == 0 and summary.last_activity is None
    assert summary.folders == [] and summary.file_churn == {} and summary.sampled_commits == 0
    assert len(summary.weekly) == 12 and not summary.partial


def test_last_activity_prefers_the_newest_known_date() -> None:
    old = NOW - timedelta(days=400)
    assert summarize_history([], NOW, last_activity=old).last_activity == old
    recent = [commit(3), commit(1)]
    assert summarize_history(recent, NOW).last_activity == NOW - timedelta(days=1)
    assert summarize_history(recent, NOW, last_activity=old).last_activity == NOW - timedelta(
        days=1
    )


def test_summary_counts_and_flags() -> None:
    commits = [commit(1, "ana", ("app/a.py",)), commit(2, "ben", None)]
    summary = summarize_history(commits, NOW, partial=True)
    assert (summary.total_commits, summary.sampled_commits, summary.partial) == (2, 1, True)
    assert summary.window_weeks == 12 and summary.churn_window_days == 182


def test_summary_is_json_serialisable_and_deterministic() -> None:
    commits = [commit(1, "ana", ("app/a.py",)), commit(9, "ben", ("web/x.ts",))]
    first = summarize_history(commits, NOW).model_dump(mode="json")
    assert first == summarize_history(list(reversed(commits)), NOW).model_dump(mode="json")
    assert first["weekly"][-1]["week_start"] == "2026-12-14"
