"""Known answers for the sample repository's metrics, worked out by hand.

The history is SAMPLE_COMMITS (tests/sample_repo.py) read at a fixed "now", so none of these
numbers depend on today's date. Every literal below was derived from the commits and the
source files, not copied from the code's output.
"""

from datetime import UTC, date, datetime

import pytest

from app.analysis.commits import CommitRecord, summarize_history
from app.analysis.complexity import FILE_LINES_LIMIT, FUNCTION_CCN_LIMIT, flag_reasons, measure_file
from app.analysis.hotspots import FileSignal, score_hotspots
from app.schemas.analysis import CommitInsights
from tests.sample_repo import (
    FIXTURE_DIR,
    HISTORY_NOW,
    SAMPLE_COMMITS,
    build_sample_repo,
)


@pytest.fixture(scope="module")
def insights() -> CommitInsights:
    records = [
        CommitRecord(
            sha=c.sha,
            author=c.author,
            committed_at=c.committed_at,
            files=None if c.merge else c.files,  # A merge's files are never read
        )
        for c in SAMPLE_COMMITS
    ]
    return summarize_history(records, HISTORY_NOW)


# ---- commit history --------------------------------------------------------------------


def test_commits_per_week(insights: CommitInsights) -> None:
    assert [(w.week_start, w.commits) for w in insights.weekly] == [
        (date(2026, 9, 28), 0),
        (date(2026, 10, 5), 0),
        (date(2026, 10, 12), 0),
        (date(2026, 10, 19), 0),
        (date(2026, 10, 26), 0),
        (date(2026, 11, 2), 1),  # Fri 6 Nov
        (date(2026, 11, 9), 0),
        (date(2026, 11, 16), 0),
        (date(2026, 11, 23), 1),  # Thu 26 Nov
        (date(2026, 11, 30), 1),  # The merge, Sun 6 Dec
        (date(2026, 12, 7), 2),  # Mon 7 Dec, twice
        (date(2026, 12, 14), 3),  # Mon 14, Tue 15 and Wed 16 Dec
    ]
    assert insights.total_commits == 8  # The ninth is 100 days old, outside the 12 weeks
    assert insights.window_weeks == 12


def test_last_activity_and_sampling(insights: CommitInsights) -> None:
    assert insights.last_activity == datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
    assert insights.sampled_commits == 8  # Nine commits, minus the merge
    assert insights.partial is False


def test_top_contributors_per_top_level_folder(insights: CommitInsights) -> None:
    folders = {f.folder: f for f in insights.folders}
    assert [f.folder for f in insights.folders] == ["app", "web", "(root)"]  # Busiest first

    # app: commits 1 and 3 and 9 by ana, 2 and 5 and 8 by ben. A tie breaks on the name.
    assert folders["app"].commits == 6
    assert [(c.login, c.commits) for c in folders["app"].contributors] == [("ana", 3), ("ben", 3)]
    # web: commit 2 by ben; 4 and 7 by cy. Commit 7 touches two files there but counts once.
    assert folders["web"].commits == 3
    assert [(c.login, c.commits) for c in folders["web"].contributors] == [("cy", 2), ("ben", 1)]
    # README.md is at the top of the repo
    assert folders["(root)"].commits == 1
    assert [(c.login, c.commits) for c in folders["(root)"].contributors] == [("ana", 1)]


def test_commits_touching_each_file_in_six_months(insights: CommitInsights) -> None:
    assert insights.file_churn == {
        "app/service.py": 5,  # Commits 1, 2, 3, 5 and 9
        "app/utils.py": 2,  # 3 and 8
        "web/api.ts": 2,  # 2 and 4
        "web/format.ts": 2,  # 4 and 7
        "README.md": 1,
        "app/main.py": 1,
        "app/models.py": 1,  # Commit 6 is a merge and is not read
        "web/components/Button.tsx": 1,
    }
    assert insights.churn_window_days == 182


# ---- complexity ------------------------------------------------------------------------


def ccn(path: str) -> int | None:
    return measure_file(path, (FIXTURE_DIR / path).read_text(encoding="utf-8")).max_ccn


def test_the_highest_function_complexity_of_each_file() -> None:
    # process() has 22 branches, so its cyclomatic complexity is 23. A ternary adds one.
    assert {
        "app/service.py": ccn("app/service.py"),
        "app/models.py": ccn("app/models.py"),
        "app/utils.py": ccn("app/utils.py"),
        "app/main.py": ccn("app/main.py"),
        "web/api.ts": ccn("web/api.ts"),
        "web/format.ts": ccn("web/format.ts"),  # pad() has a ternary
        "web/b.ts": ccn("web/b.ts"),
        "web/components/Button.tsx": ccn("web/components/Button.tsx"),
        "README.md": ccn("README.md"),
    } == {
        "app/service.py": 23,
        "app/models.py": 2,
        "app/utils.py": 1,
        "app/main.py": 1,
        "web/api.ts": 1,
        "web/format.ts": 2,
        "web/b.ts": 2,
        "web/components/Button.tsx": 1,
        "README.md": None,
    }


def test_which_files_are_flagged(tmp_path) -> None:  # type: ignore[no-untyped-def]
    root = build_sample_repo(tmp_path / "repo")
    flagged = {}
    for path in sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()):
        if path.startswith(("node_modules", "dist", "static")) or path == "package-lock.json":
            continue
        text = (root / path).read_text(encoding="utf-8")
        loc = text.count("\n") + (0 if text.endswith("\n") else 1) if text else 0
        reasons = flag_reasons(measure_file(path, text).max_ccn, loc)
        if reasons:
            flagged[path] = reasons
    assert flagged == {
        "app/service.py": ["complex_function"],  # 23 is over 15
        "app/tables.py": ["large_file"],  # 525 lines is over 500, but every function is trivial
    }
    assert (FUNCTION_CCN_LIMIT, FILE_LINES_LIMIT) == (15, 500)


# ---- hotspots --------------------------------------------------------------------------


def test_the_hotspot_ranking(insights: CommitInsights) -> None:
    paths = [
        "app/service.py",
        "app/models.py",
        "app/utils.py",
        "app/main.py",
        "web/api.ts",
        "web/format.ts",
        "web/components/Button.tsx",
        "README.md",
    ]
    signals = [FileSignal(p, insights.file_churn.get(p, 0), ccn(p)) for p in paths]
    hotspots = score_hotspots(signals)

    # Highest churn is 5 (service.py), highest complexity is 23 (service.py): every score is
    # churn * complexity / 115. Ties go to more churn, then more complexity, then the path.
    assert [(h.path, h.churn, h.max_ccn, h.score) for h in hotspots] == [
        ("app/service.py", 5, 23, 1.0),  # 115
        ("web/format.ts", 2, 2, 0.0348),  # 4
        ("app/utils.py", 2, 1, 0.0174),  # 2: churn 2 beats models.py's churn 1
        ("web/api.ts", 2, 1, 0.0174),  # 2: same as utils.py, so by path
        ("app/models.py", 1, 2, 0.0174),  # 2
        ("app/main.py", 1, 1, 0.0087),  # 1
        ("web/components/Button.tsx", 1, 1, 0.0087),  # 1
    ]
    # README.md changed but has no function to be complex, so it is not a hotspot.
    assert "README.md" not in {h.path for h in hotspots}
    top = hotspots[0]
    assert (top.churn_norm, top.complexity_norm) == (1.0, 1.0)
    fmt = hotspots[1]
    assert (fmt.churn_norm, fmt.complexity_norm) == (0.4, 0.087)  # 2/5 and 2/23
