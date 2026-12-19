"""Re-running the analyses: the run state and lock, the four steps, and the worker task."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import redis.asyncio as aioredis
import respx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analysis.registry import NPM_URL, PYPI_URL, RegistryClient
from app.core.config import Settings, get_settings
from app.models import (
    Analysis,
    AnalysisKind,
    FileNode,
    IngestionJob,
    Repository,
    RepoStatus,
    RepoSummary,
)
from app.schemas.analysis import CommitInsights, HotspotReport, RiskReport
from app.services.analysis_run import (
    begin_run,
    end_run,
    read_run_state,
    run_analysis,
    schedule_analysis,
)
from app.services.github import GitHubClient, build_http_client
from app.services.llm import LLMClient
from app.services.risk import run_risk_report
from app.workers.tasks import analyze_repo, ingest_repo
from tests.fake_llm import FakeCompleter, response, unavailable_error
from tests.indexing import index_directory
from tests.integration.conftest import ZIP_URL
from tests.sample_repo import build_sample_repo, zip_sample_repo

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
COMMITS = "https://api.github.com/repos/o/n/commits"


def sha_of(n: int) -> str:
    return f"{n:040x}"


def commit(n: int, hours_ago: int, *, merge: bool = False) -> dict[str, object]:
    when = (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "sha": sha_of(n),
        "commit": {"author": {"name": "ana", "date": when}, "committer": {"date": when}},
        "author": {"login": "ana"},
        "parents": [{"sha": "p" * 40}] * (2 if merge else 1),
    }


def mock_history() -> None:
    """Three commits that touch app/service.py, api.ts, models.py and utils.py, and a merge."""
    respx.get(COMMITS).respond(
        json=[commit(1, 2), commit(2, 30), commit(3, 50), commit(4, 60, merge=True)]
    )
    files = {
        1: ["app/service.py", "app/models.py"],
        2: ["app/service.py", "web/api.ts"],
        3: ["app/service.py", "app/utils.py", "web/api.ts"],
    }
    for n, paths in files.items():
        respx.get(f"{COMMITS}/{sha_of(n)}").respond(
            json={"files": [{"filename": p} for p in paths]}
        )


def mock_registries(react: str = "19.1.0") -> None:
    latest = {"axios": "1.7.9", "express": "5.1.0", "lodash": "4.17.21", "react": react}
    for name, version in {**latest, "typescript": "5.7.2"}.items():
        respx.get(f"{NPM_URL}/{name}/latest").respond(json={"version": version})
    pypi = {"flask": "3.1.0", "requests": "2.32.3", "pydantic": "2.10.0"}
    for name, version in pypi.items():
        respx.get(f"{PYPI_URL}/{name}/json").respond(json={"info": {"version": version}})


def github() -> GitHubClient:
    return GitHubClient(build_http_client(Settings(github_token="")))  # type: ignore[arg-type]


def registry() -> RegistryClient:
    return RegistryClient(httpx.AsyncClient(timeout=2.0))


@pytest.fixture(autouse=True)
async def clean_keys(redis_client: aioredis.Redis) -> None:
    for pattern in ("analysis:run:*", "analysis:lock:*"):
        for key in await redis_client.keys(pattern):
            await redis_client.delete(key)


# ---- the run state and lock ------------------------------------------------------------


async def test_the_lock_allows_one_run_at_a_time(redis_client: aioredis.Redis) -> None:
    first = await begin_run(redis_client, 4242)
    assert first is not None and first.state == "running"
    assert await begin_run(redis_client, 4242) is None
    assert await begin_run(redis_client, 4243) is not None  # Another repo is independent


async def test_a_finished_run_does_not_block_the_next_one(redis_client: aioredis.Redis) -> None:
    """Regression: the finished state is kept for a day, but the lock is released at once."""
    state = await begin_run(redis_client, 4242)
    assert state is not None
    done = await end_run(redis_client, 4242, state, "done", None)
    assert done.state == "done" and done.finished_at is not None
    assert await read_run_state(redis_client, 4242) == done
    assert await redis_client.ttl("analysis:run:4242") > 3600  # The result stays visible
    assert await begin_run(redis_client, 4242) is not None  # And a new run may start


async def test_the_lock_and_the_running_state_expire_on_their_own(
    redis_client: aioredis.Redis,
) -> None:
    await begin_run(redis_client, 4242)
    for key in ("analysis:lock:4242", "analysis:run:4242"):
        assert 0 < await redis_client.ttl(key) <= 900  # A dead worker cannot block it forever


async def test_unreadable_state_is_treated_as_none(redis_client: aioredis.Redis) -> None:
    await redis_client.set("analysis:run:4242", "not json")
    assert await read_run_state(redis_client, 4242) is None
    assert await read_run_state(redis_client, 999) is None


async def test_scheduling_queues_once_and_releases_the_lock_if_queueing_fails(
    redis_client: aioredis.Redis,
) -> None:
    queued: list[int] = []

    async def enqueue(repo_id: int) -> None:
        queued.append(repo_id)

    assert await schedule_analysis(redis_client, enqueue, 4242) is True
    assert await schedule_analysis(redis_client, enqueue, 4242) is False
    assert queued == [4242]

    async def broken(repo_id: int) -> None:
        raise ConnectionError("down")

    with pytest.raises(ConnectionError):
        await schedule_analysis(redis_client, broken, 4300)
    assert await redis_client.exists("analysis:lock:4300", "analysis:run:4300") == 0
    assert await schedule_analysis(redis_client, enqueue, 4300) is True


# ---- the four steps --------------------------------------------------------------------


@pytest.fixture
async def indexed(db_session: AsyncSession, tmp_path: Path) -> tuple[int, Path]:
    repo = Repository(
        owner="o", name="n", default_branch="main", commit_sha="a" * 40, status=RepoStatus.READY
    )
    db_session.add(repo)
    await db_session.flush()
    root = build_sample_repo(tmp_path / "repo")
    return repo.id, root


async def seed_risk(session: AsyncSession, repo_id: int, root: Path) -> None:
    """What ingestion leaves behind: the risk report with the dependencies it found."""
    scan = await index_directory(session, repo_id, root)
    await run_risk_report(session, repo_id, scan, registry())


async def stored(session: AsyncSession, repo_id: int) -> dict[AnalysisKind, Analysis]:
    session.expire_all()
    rows = await session.scalars(select(Analysis).where(Analysis.repo_id == repo_id))
    return {row.kind: row for row in rows}


@respx.mock
async def test_a_full_run_refreshes_every_analysis(
    db_session: AsyncSession, redis_client: aioredis.Redis, indexed: tuple[int, Path]
) -> None:
    repo_id, root = indexed
    mock_registries(react="19.1.0")
    await seed_risk(db_session, repo_id, root)
    before = RiskReport.model_validate(
        (await stored(db_session, repo_id))[AnalysisKind.RISK].findings
    )
    assert next(d for d in before.dependencies if d.name == "react").latest == "19.1.0"

    mock_registries(react="20.0.0")  # The registry moved on since ingestion
    mock_history()
    state = await run_analysis(
        db_session, redis_client, github(), registry(), repo_id, Settings(), now=NOW
    )

    assert (state.state, state.error_code) == ("done", None) and state.finished_at is not None
    assert await read_run_state(redis_client, repo_id) == state
    assert await redis_client.exists(f"analysis:lock:{repo_id}") == 0

    rows = await stored(db_session, repo_id)
    assert set(rows) == {
        AnalysisKind.COMMIT_INSIGHTS,
        AnalysisKind.COMPLEXITY,
        AnalysisKind.HOTSPOTS,
        AnalysisKind.RISK,
    }
    insights = CommitInsights.model_validate(rows[AnalysisKind.COMMIT_INSIGHTS].findings)
    assert (insights.total_commits, insights.sampled_commits) == (4, 3)  # The merge is not read
    assert insights.file_churn["app/service.py"] == 3

    hotspots = HotspotReport.model_validate(rows[AnalysisKind.HOTSPOTS].findings)
    assert hotspots.churn_available
    assert [h.path for h in hotspots.hotspots] == [
        "app/service.py",  # 3 commits x complexity 23
        "web/api.ts",  # ties with models.py on score; more churn wins
        "app/models.py",
        "app/utils.py",
    ]
    assert hotspots.hotspots[0].score == 1.0

    risk = RiskReport.model_validate(rows[AnalysisKind.RISK].findings)
    assert next(d for d in risk.dependencies if d.name == "react").latest == "20.0.0"
    assert risk.secrets_total == 3  # Kept from ingestion: the files are gone now
    assert [f.folder for f in risk.untested_folders] == ["web", "web/components"]

    churn = await db_session.scalar(
        select(FileNode.churn).where(FileNode.repo_id == repo_id, FileNode.path == "app/service.py")
    )
    assert churn == 3


@respx.mock
async def test_a_github_outage_leaves_the_other_steps_done(
    db_session: AsyncSession, redis_client: aioredis.Redis, indexed: tuple[int, Path]
) -> None:
    repo_id, root = indexed
    mock_registries()
    await seed_risk(db_session, repo_id, root)
    respx.get(COMMITS).respond(
        403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "9999999999"}
    )
    state = await run_analysis(
        db_session, redis_client, github(), registry(), repo_id, Settings(), now=NOW
    )
    assert (state.state, state.error_code) == ("partial", "github_rate_limited")
    rows = await stored(db_session, repo_id)
    assert AnalysisKind.COMMIT_INSIGHTS not in rows
    assert {AnalysisKind.COMPLEXITY, AnalysisKind.HOTSPOTS, AnalysisKind.RISK} <= set(rows)
    hotspots = HotspotReport.model_validate(rows[AnalysisKind.HOTSPOTS].findings)
    assert hotspots.churn_available is False and hotspots.hotspots == []


@respx.mock
async def test_a_repo_without_a_risk_report_skips_that_step_quietly(
    db_session: AsyncSession, redis_client: aioredis.Redis, indexed: tuple[int, Path]
) -> None:
    repo_id, root = indexed
    await index_directory(db_session, repo_id, root)
    mock_history()
    state = await run_analysis(
        db_session, redis_client, github(), registry(), repo_id, Settings(), now=NOW
    )
    assert state.state == "done"
    assert AnalysisKind.RISK not in await stored(db_session, repo_id)


SUMMARY_MODEL = "gemini/fake"
SUMMARY_TEXT = "A small shop with a Python order service and a TypeScript client, as a demo."


def summary_llm(behaviour: object) -> tuple[LLMClient, FakeCompleter]:
    completer = FakeCompleter({SUMMARY_MODEL: behaviour})
    settings = get_settings().model_copy(update={"llm_model": SUMMARY_MODEL, "llm_fallback": ""})
    return LLMClient(settings=settings, completer=completer), completer


def overview_calls(completer: FakeCompleter) -> int:
    """Calls that asked for prose; the architecture labels ask for JSON."""
    return sum(1 for call in completer.calls if not call.get("response_format"))


@respx.mock
async def test_a_run_writes_a_missing_summary_and_leaves_an_existing_one_alone(
    db_session: AsyncSession, redis_client: aioredis.Redis, indexed: tuple[int, Path]
) -> None:
    repo_id, root = indexed
    await index_directory(db_session, repo_id, root)
    mock_registries()
    mock_history()
    llm, completer = summary_llm(response(SUMMARY_TEXT))

    state = await run_analysis(
        db_session, redis_client, github(), registry(), repo_id, Settings(), now=NOW, llm=llm
    )
    assert state.state == "done" and overview_calls(completer) == 1
    db_session.expire_all()
    assert (await db_session.get(RepoSummary, repo_id)).summary == SUMMARY_TEXT  # type: ignore[union-attr]

    # A second run does not spend model quota on a summary that exists.
    await run_analysis(
        db_session, redis_client, github(), registry(), repo_id, Settings(), now=NOW, llm=llm
    )
    assert overview_calls(completer) == 1


@respx.mock
async def test_a_model_outage_does_not_spoil_the_run(
    db_session: AsyncSession, redis_client: aioredis.Redis, indexed: tuple[int, Path]
) -> None:
    repo_id, root = indexed
    await index_directory(db_session, repo_id, root)
    mock_registries()
    mock_history()
    llm, _ = summary_llm(unavailable_error(SUMMARY_MODEL))
    state = await run_analysis(
        db_session, redis_client, github(), registry(), repo_id, Settings(), now=NOW, llm=llm
    )
    assert (state.state, state.error_code) == ("done", None)
    db_session.expire_all()
    row = await db_session.get(RepoSummary, repo_id)
    assert row is not None and row.summary == "" and row.stack["frameworks"]  # type: ignore[index]


@respx.mock
async def test_a_run_without_a_model_does_not_touch_the_summary(
    db_session: AsyncSession, redis_client: aioredis.Redis, indexed: tuple[int, Path]
) -> None:
    repo_id, root = indexed
    await index_directory(db_session, repo_id, root)
    mock_registries()
    mock_history()
    await run_analysis(db_session, redis_client, github(), registry(), repo_id, Settings(), now=NOW)
    assert await db_session.get(RepoSummary, repo_id) is None


@respx.mock
async def test_a_run_labels_the_architecture_once_and_then_leaves_it_alone(
    db_session: AsyncSession, redis_client: aioredis.Redis, indexed: tuple[int, Path]
) -> None:
    from app.schemas.architecture import Architecture
    from tests.fake_llm import RepoCompleter

    repo_id, root = indexed
    await index_directory(db_session, repo_id, root)
    mock_registries()
    mock_history()
    completer = RepoCompleter(SUMMARY_TEXT)
    settings = get_settings().model_copy(update={"llm_model": SUMMARY_MODEL, "llm_fallback": ""})
    llm = LLMClient(settings=settings, completer=completer)

    await run_analysis(
        db_session, redis_client, github(), registry(), repo_id, Settings(), now=NOW, llm=llm
    )
    db_session.expire_all()
    row = await db_session.get(RepoSummary, repo_id)
    assert row is not None and row.architecture is not None
    assert Architecture.model_validate(row.architecture).source == "model"
    assert row.summary == SUMMARY_TEXT
    calls = len(completer.calls)  # The overview, the labels and the finding notes

    await run_analysis(
        db_session, redis_client, github(), registry(), repo_id, Settings(), now=NOW, llm=llm
    )
    assert calls == 3 and len(completer.calls) == calls


async def test_a_deleted_repo_ends_the_run_as_failed(
    db_session: AsyncSession, redis_client: aioredis.Redis
) -> None:
    state = await run_analysis(db_session, redis_client, github(), registry(), 987654, Settings())
    assert (state.state, state.error_code) == ("failed", "not_found")
    assert await redis_client.exists("analysis:lock:987654") == 0


# ---- ingest, then the scheduled analysis, through the real tasks ------------------------


@respx.mock
async def test_ingestion_schedules_one_analysis_and_the_task_runs_it(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    redis_client: aioredis.Redis,
    analysis_queue: list[int],
    tmp_path: Path,
) -> None:
    mock_registries()
    respx.get(ZIP_URL).respond(content=zip_sample_repo(build_sample_repo(tmp_path / "repo")))
    await asyncio.to_thread(ingest_repo.run, committed_job)

    async with session_factory() as session:
        repo_id = await session.scalar(
            select(Repository.id).where(Repository.owner == "o", Repository.name == "n")
        )
    assert analysis_queue == [repo_id]  # Queued once, after the index was done
    scheduled = await read_run_state(redis_client, repo_id)
    assert scheduled is not None and scheduled.state == "running"

    # The worker picks the task up. Commit history comes from (mocked) GitHub.
    mock_history()
    await asyncio.to_thread(analyze_repo.run, repo_id)

    final = await read_run_state(redis_client, repo_id)
    assert final is not None and final.state in ("done", "partial")
    async with session_factory() as session:
        kinds = set(await session.scalars(select(Analysis.kind).where(Analysis.repo_id == repo_id)))
    assert AnalysisKind.COMPLEXITY in kinds and AnalysisKind.RISK in kinds
    assert await redis_client.exists(f"analysis:lock:{repo_id}") == 0
    await redis_client.delete(f"analysis:run:{repo_id}")


@respx.mock
async def test_nothing_is_scheduled_when_ingestion_fails(
    committed_job: int, analysis_queue: list[int]
) -> None:
    respx.get(ZIP_URL).respond(404)
    await asyncio.to_thread(ingest_repo.run, committed_job)
    assert analysis_queue == []


@respx.mock
async def test_a_queue_failure_does_not_fail_the_index(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def broken(repo_id: int) -> None:
        raise ConnectionError("broker down")

    monkeypatch.setattr("app.workers.tasks.enqueue_analysis", broken)
    respx.get(ZIP_URL).respond(content=zip_sample_repo(build_sample_repo(tmp_path / "repo")))
    await asyncio.to_thread(ingest_repo.run, committed_job)
    async with session_factory() as session:
        job = await session.get(IngestionJob, committed_job)
    assert job is not None and job.stage.value == "done"


def test_the_task_is_routed_to_the_analysis_queue() -> None:
    from app.workers.celery_app import ANALYSIS_QUEUE, celery_app

    assert celery_app.conf.task_routes["analyze_repo"] == {"queue": ANALYSIS_QUEUE}
    assert analyze_repo.max_retries == 0
    assert json.dumps(celery_app.conf.task_serializer) == '"json"'
