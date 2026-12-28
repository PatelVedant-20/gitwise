"""The sample repository through the real tasks, against the hand-worked answers.

Ingestion (mocked download and registries), then the scheduled analysis (mocked GitHub), with
everything read back from the database. The numbers are the ones worked out in
tests/unit/test_known_answers.py.
"""

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest
import redis.asyncio as aioredis
import respx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analysis.registry import NPM_URL, PYPI_URL
from app.models import Analysis, AnalysisKind, FileNode, Repository
from app.schemas.analysis import CommitInsights, ComplexityReport, HotspotReport, RiskReport
from app.workers.tasks import analyze_repo, ingest_repo
from tests.integration.conftest import ZIP_URL
from tests.sample_repo import (
    FAKE_AWS_KEY,
    FAKE_GITHUB_TOKEN,
    FAKE_PASSWORD,
    INDEXED_FILES,
    build_sample_repo,
    mock_sample_history,
    zip_sample_repo,
)

NPM_LATEST = {
    "axios": "1.7.9",
    "express": "5.1.0",
    "lodash": "4.17.21",
    "react": "19.1.0",
    "typescript": "5.7.2",
}
PYPI_LATEST = {"flask": "3.1.0", "requests": "2.32.3", "pydantic": "2.10.0"}


@pytest.fixture
async def analysed(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    redis_client: aioredis.Redis,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[AnalysisKind, Analysis]:
    """Ingest the sample repo, run the analysis it schedules, and return what was stored."""
    # The history is read relative to "now", which the task takes from the clock.
    # The weekly buckets are cut in app.services.history, which reads its own clock.
    clock = type("Clock", (datetime,), {"now": classmethod(lambda cls, tz=None: _NOW)})
    monkeypatch.setattr("app.services.analysis_run.datetime", clock)
    monkeypatch.setattr("app.services.history.datetime", clock)
    with respx.mock:
        for name, version in NPM_LATEST.items():
            respx.get(f"{NPM_URL}/{name}/latest").respond(json={"version": version})
        for name, version in PYPI_LATEST.items():
            respx.get(f"{PYPI_URL}/{name}/json").respond(json={"info": {"version": version}})
        respx.get(ZIP_URL).respond(content=zip_sample_repo(build_sample_repo(tmp_path / "repo")))
        await asyncio.to_thread(ingest_repo.run, committed_job)

        async with session_factory() as session:
            repo_id = await session.scalar(
                select(Repository.id).where(Repository.owner == "o", Repository.name == "n")
            )
        mock_sample_history()
        await asyncio.to_thread(analyze_repo.run, repo_id)

    async with session_factory() as session:
        rows = await session.scalars(select(Analysis).where(Analysis.repo_id == repo_id))
        result = {row.kind: row for row in rows}
    for key in await redis_client.keys(f"analysis:*:{repo_id}"):
        await redis_client.delete(key)
    return result


_NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


async def test_every_analysis_was_stored(analysed: dict[AnalysisKind, Analysis]) -> None:
    assert set(analysed) == {
        AnalysisKind.COMMIT_INSIGHTS,
        AnalysisKind.COMPLEXITY,
        AnalysisKind.HOTSPOTS,
        AnalysisKind.RISK,
    }


async def test_stored_commit_insights(analysed: dict[AnalysisKind, Analysis]) -> None:
    insights = CommitInsights.model_validate(analysed[AnalysisKind.COMMIT_INSIGHTS].findings)
    assert [w.commits for w in insights.weekly] == [0, 0, 0, 0, 0, 1, 0, 0, 1, 1, 2, 3]
    assert insights.total_commits == 8 and insights.sampled_commits == 8
    assert insights.last_activity == datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
    folders = {f.folder: [(c.login, c.commits) for c in f.contributors] for f in insights.folders}
    assert folders == {
        "app": [("ana", 3), ("ben", 3)],
        "web": [("cy", 2), ("ben", 1)],
        "(root)": [("ana", 1)],
    }
    assert insights.file_churn["app/service.py"] == 5


async def test_stored_hotspots_match_the_expected_ranking(
    analysed: dict[AnalysisKind, Analysis],
) -> None:
    """Phase 5 gate: the hotspot list for the sample repo is the expected one."""
    report = HotspotReport.model_validate(analysed[AnalysisKind.HOTSPOTS].findings)
    assert report.churn_available and report.sampled_commits == 8 and not report.partial
    assert [(h.path, h.churn, h.max_ccn, h.score) for h in report.hotspots] == [
        ("app/service.py", 5, 23, 1.0),
        ("web/format.ts", 2, 2, 0.0348),
        ("app/utils.py", 2, 1, 0.0174),
        ("web/api.ts", 2, 1, 0.0174),
        ("app/models.py", 1, 2, 0.0174),
        ("app/main.py", 1, 1, 0.0087),
        ("web/components/Button.tsx", 1, 1, 0.0087),
    ]


async def test_stored_complexity_report(analysed: dict[AnalysisKind, Analysis]) -> None:
    report = ComplexityReport.model_validate(analysed[AnalysisKind.COMPLEXITY].findings)
    assert [(f.path, f.loc, f.max_ccn, f.reasons) for f in report.flagged] == [
        ("app/service.py", 64, 23, ["complex_function"]),
        ("app/tables.py", 525, 1, ["large_file"]),
    ]
    assert report.flagged_total == 2 and report.max_ccn == 23
    assert (report.files_total, report.files_measured) == (len(INDEXED_FILES), 15)
    # The highest complexity per measured file adds up to 38 over 15 files.
    assert report.average_max_ccn == 2.53


async def test_stored_risk_report(analysed: dict[AnalysisKind, Analysis]) -> None:
    report = RiskReport.model_validate(analysed[AnalysisKind.RISK].findings)

    outdated = [
        (d.name, d.declared, d.latest, d.majors_behind)
        for d in report.dependencies
        if d.status == "outdated"
    ]
    assert outdated == [
        ("express", "3.0.0", "5.1.0", 2),
        ("flask", "1.1.2", "3.1.0", 2),
        ("react", "17.0.2", "19.1.0", 2),
    ]
    by_status: dict[str, list[str]] = {}
    for d in report.dependencies:
        by_status.setdefault(d.status, []).append(d.name)
    assert by_status == {
        "outdated": ["express", "flask", "react"],
        "ok": ["axios", "lodash", "pydantic", "requests", "typescript"],
        "unpinned": ["click", "django"],  # >=7.0 and >=2.2 allow the latest
    }
    assert (report.dependencies_total, report.outdated_total) == (10, 3)

    assert [(f.folder, f.source_files, f.loc) for f in report.untested_folders] == [
        ("web", 6, 48),
        ("web/components", 1, 7),
    ]
    assert [(s.path, s.line, s.type) for s in report.secrets] == [
        ("app/settings_dev.py", 3, "aws_access_key"),
        ("app/settings_dev.py", 4, "github_token"),
        ("app/settings_dev.py", 6, "generic_secret"),
    ]
    assert report.secrets_total == 3
    stored = str(analysed[AnalysisKind.RISK].findings)
    assert not any(v in stored for v in (FAKE_AWS_KEY, FAKE_GITHUB_TOKEN, FAKE_PASSWORD))


async def test_churn_was_written_to_the_files(
    analysed: dict[AnalysisKind, Analysis],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo_id = analysed[AnalysisKind.HOTSPOTS].repo_id
    async with session_factory() as session:
        rows = await session.execute(
            select(FileNode.path, FileNode.churn, FileNode.complexity).where(
                FileNode.repo_id == repo_id
            )
        )
        nodes = {path: (churn, ccn) for path, churn, ccn in rows}
    assert nodes["app/service.py"] == (5, 23)
    assert nodes["web/format.ts"] == (2, 2)
    assert nodes["app/tables.py"] == (0, 1)  # In the snapshot, never touched
    assert nodes["README.md"] == (1, None)  # Touched, but no function to measure
