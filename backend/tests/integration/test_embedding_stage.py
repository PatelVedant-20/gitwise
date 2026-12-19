"""The resumable embedding stage, on a real database with a fake embedder.

Nothing here reaches a model provider: the embedder is `FakeEmbeddingProvider`, which can run
out of "quota" on demand, and the zipball is served by respx.
"""

import asyncio
import math
from typing import Any

import pytest
import respx
from httpx import AsyncClient
from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.db.seed import fake_embedding
from app.models import CodeChunk, IngestionJob, JobStage, Repository, RepoStatus
from app.services import ingestion
from app.services.embedding_stage import coverage, embed_pending, embedding_text
from app.services.embeddings import EmbeddingError
from app.services.ingest_errors import EmbeddingStageError, QuotaPaused
from app.services.progress import JobEvent
from app.workers import tasks
from app.workers.tasks import ingest_repo, pause_seconds
from tests.fake_embeddings import FakeEmbeddingProvider
from tests.github_mocks import mock_github
from tests.integration.conftest import ZIP_URL
from tests.integration.test_api_repos_import import HEADERS, URL
from tests.integration.test_worker import PROJECT, zip_bytes

# Ten chunks are made from PROJECT. Batches of three leave a short last batch.
BATCH = 3


def settings(**overrides: Any) -> Settings:
    return get_settings().model_copy(update={"embed_batch_size": BATCH, **overrides})


class Events:
    def __init__(self) -> None:
        self.events: list[JobEvent] = []

    async def __call__(self, event: JobEvent) -> None:
        self.events.append(event)


async def run_job(
    factory: async_sessionmaker[AsyncSession],
    job_id: int,
    embedder: FakeEmbeddingProvider | None,
    events: Events | None = None,
    **overrides: Any,
) -> None:
    async with factory() as session:
        await ingestion.process_job(
            session,
            job_id,
            settings(**overrides),
            events or ingestion._noop_publish,
            embedder=embedder,
        )


async def state(
    factory: async_sessionmaker[AsyncSession], job_id: int
) -> tuple[IngestionJob, Repository, int, int]:
    async with factory() as session:
        job = await session.get(IngestionJob, job_id)
        assert job is not None
        repo = await session.get(Repository, job.repo_id)
        assert repo is not None
        cov = await coverage(session, repo.id)
        return job, repo, cov.embedded, cov.total


@pytest.fixture(autouse=True)
def zipball() -> Any:
    with respx.mock(assert_all_called=False) as router:
        router.get(ZIP_URL).respond(content=zip_bytes(PROJECT))
        yield router


# ---- the stage ----------------------------------------------------------------------------


async def test_every_chunk_gets_a_unit_vector_and_the_job_finishes(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    embedder = FakeEmbeddingProvider()
    await run_job(session_factory, committed_job, embedder)

    job, repo, embedded, total = await state(session_factory, committed_job)
    assert total >= 8 and embedded == total
    assert (job.stage, job.progress, job.error_code) == (JobStage.DONE, 100, None)
    assert repo.status == RepoStatus.READY
    assert sum(embedder.batches) == total and max(embedder.batches) == BATCH

    async with session_factory() as session:
        rows = (
            await session.execute(
                select(CodeChunk.path, CodeChunk.symbol, CodeChunk.content, CodeChunk.embedding)
                .where(CodeChunk.repo_id == repo.id)
                .order_by(CodeChunk.id)
            )
        ).all()
    for path, symbol, content, vector in rows:
        assert len(vector) == 768
        assert math.sqrt(sum(float(v) ** 2 for v in vector)) == pytest.approx(1.0, abs=1e-4)
        # What was embedded is the chunk's location and code, and it is stored against that chunk.
        expected = fake_embedding(embedding_text(path, symbol, content))
        assert [float(v) for v in vector] == pytest.approx(expected, abs=1e-5)


def test_the_embedded_text_carries_the_path_and_symbol() -> None:
    assert embedding_text("app/a.py", "fa", "def fa(): ...") == (
        "File: app/a.py\nSymbol: fa\n\ndef fa(): ..."
    )
    assert embedding_text("README.md", None, "# Demo") == "File: README.md\n\n# Demo"


async def test_only_chunks_without_a_vector_are_embedded(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run_job(session_factory, committed_job, None)  # Parse only: every vector is NULL
    job, repo, embedded, total = await state(session_factory, committed_job)
    assert embedded == 0

    marker = fake_embedding("already there")
    async with session_factory() as session:
        done_ids = list(
            await session.scalars(
                select(CodeChunk.id)
                .where(CodeChunk.repo_id == repo.id)
                .order_by(CodeChunk.id)
                .limit(4)
            )
        )
        await session.execute(
            update(CodeChunk).where(CodeChunk.id.in_(done_ids)).values(embedding=marker)
        )
        stored = await session.get(IngestionJob, committed_job)
        assert stored is not None
        stored.stage = JobStage.EMBEDDING  # As if a run stopped here
        await session.commit()

    embedder = FakeEmbeddingProvider()
    await run_job(session_factory, committed_job, embedder)

    assert len(embedder.documents) == total - 4  # The four finished ones were not sent again
    async with session_factory() as session:
        untouched = (
            await session.execute(select(CodeChunk.embedding).where(CodeChunk.id.in_(done_ids)))
        ).scalars()
        assert all([float(v) for v in vec] == pytest.approx(marker, abs=1e-5) for vec in untouched)
    assert (await state(session_factory, committed_job))[0].stage == JobStage.DONE


async def test_resuming_does_not_download_or_parse_again(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], zipball: Any
) -> None:
    await run_job(session_factory, committed_job, None)
    assert zipball.calls.call_count == 1
    async with session_factory() as session:
        before = list(await session.scalars(select(CodeChunk.id).order_by(CodeChunk.id)))
        stored = await session.get(IngestionJob, committed_job)
        assert stored is not None
        stored.stage = JobStage.EMBEDDING
        await session.commit()

    await run_job(session_factory, committed_job, FakeEmbeddingProvider())
    assert zipball.calls.call_count == 1  # No second download
    async with session_factory() as session:
        assert list(await session.scalars(select(CodeChunk.id).order_by(CodeChunk.id))) == before


async def test_a_job_that_stopped_while_parsing_still_starts_clean(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], zipball: Any
) -> None:
    await run_job(session_factory, committed_job, FakeEmbeddingProvider())
    async with session_factory() as session:
        stored = await session.get(IngestionJob, committed_job)
        assert stored is not None
        stored.stage, stored.progress = JobStage.PARSING, 40
        await session.commit()
    embedder = FakeEmbeddingProvider()
    await run_job(session_factory, committed_job, embedder)
    assert zipball.calls.call_count == 2  # Downloaded and parsed again, as before this stage
    _, _, embedded, total = await state(session_factory, committed_job)
    assert embedded == total and sum(embedder.batches) == total


# ---- quota ------------------------------------------------------------------------------


async def test_quota_running_out_pauses_the_job_and_keeps_what_was_embedded(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    embedder = FakeEmbeddingProvider(fail_after=7, retry_after=1234.0)  # Two batches fit
    events = Events()
    with pytest.raises(QuotaPaused) as caught:
        await run_job(session_factory, committed_job, embedder, events)
    assert caught.value.retry_after == 1234.0
    assert (caught.value.embedded, caught.value.total >= 8) == (6, True)

    job, repo, embedded, total = await state(session_factory, committed_job)
    assert embedded == 6 < total  # Two full batches survived the stop
    assert repo.status == RepoStatus.READY  # The code can be browsed meanwhile
    assert job.stage == JobStage.EMBEDDING and job.finished_at is None
    assert job.error_code == "waiting_for_quota" and "free AI quota" in (job.error or "")
    # ...and the same notice was announced to anyone watching.
    assert events.events[-1].error_code == "waiting_for_quota"
    assert events.events[-1].stage == "embedding"


async def test_a_daily_limit_pause_says_so_and_when_it_resumes(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    embedder = FakeEmbeddingProvider(fail_after=3, retry_after=4320.0, bucket="rpd")
    events = Events()
    with pytest.raises(QuotaPaused) as caught:
        await run_job(session_factory, committed_job, embedder, events)
    assert caught.value.reason == "rpd"

    job, _, _, _ = await state(session_factory, committed_job)
    assert job.error_code == "waiting_for_quota"  # The same state, so the page and resume work
    message = job.error or ""
    assert "daily" in message and "resumes automatically" in message
    assert "1 hour 12 minutes" in message and "UTC" in message
    assert events.events[-1].error == message

    embedder.fail_after = None  # The next day: it carries on by itself
    await run_job(session_factory, committed_job, embedder)
    job, _, embedded, total = await state(session_factory, committed_job)
    assert (job.stage, job.error_code, embedded == total) == (JobStage.DONE, None, True)


async def test_after_the_quota_resets_the_job_resumes_where_it_stopped(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    embedder = FakeEmbeddingProvider(fail_after=6)
    with pytest.raises(QuotaPaused):
        await run_job(session_factory, committed_job, embedder)
    sent_before = list(embedder.documents)
    assert len(sent_before) == 6

    embedder.fail_after = None  # The quota reset
    events = Events()
    await run_job(session_factory, committed_job, embedder, events)

    job, _, embedded, total = await state(session_factory, committed_job)
    assert embedded == total and job.stage == JobStage.DONE
    assert (job.error_code, job.error) == (None, None)  # The waiting notice is gone
    assert len(embedder.documents) == total  # Each chunk was sent exactly once in all
    assert len(set(embedder.documents)) == len(embedder.documents)
    assert events.events[0].error_code is None  # The first thing announced clears the notice


async def test_progress_never_goes_backwards_and_follows_the_chunks_embedded(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    embedder = FakeEmbeddingProvider(fail_after=6)
    first = Events()
    with pytest.raises(QuotaPaused):
        await run_job(session_factory, committed_job, embedder, first)
    embedder.fail_after = None
    second = Events()
    await run_job(session_factory, committed_job, embedder, second)

    progress = [e.progress for e in [*first.events, *second.events] if e.error_code is None]
    assert progress == sorted(progress)
    embedding = [e.progress for e in [*first.events, *second.events] if e.stage == "embedding"]
    assert embedding[0] == 86 and max(embedding) <= 94 and len(set(embedding)) >= 3
    assert second.events[-1].stage == "done" and second.events[-1].progress == 100
    stages = [e.stage for e in [*first.events, *second.events]]
    order = ["downloading", "parsing", "embedding", "summarizing", "done"]
    assert stages == sorted(stages, key=order.index)


async def test_an_embedding_failure_keeps_everything_that_was_parsed(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    class Broken(FakeEmbeddingProvider):
        async def embed_documents(self, texts: list[str]) -> Any:
            raise EmbeddingError()

    with pytest.raises(EmbeddingStageError):
        await run_job(session_factory, committed_job, Broken())
    _, repo, embedded, total = await state(session_factory, committed_job)
    assert (embedded, total >= 8) == (0, True)  # Chunks are all still there
    assert repo.status == RepoStatus.READY

    async with session_factory() as session:
        await ingestion.fail_job(session, committed_job, EmbeddingStageError("x"))
    job, repo, _, total_after = await state(session_factory, committed_job)
    assert job.stage == JobStage.FAILED and job.error_code == "embedding_failed"
    assert "browsed" in (job.error or "")  # A message that says what still works
    assert repo.status == RepoStatus.READY and total_after == total  # Still browsable


async def test_without_an_embedder_the_stage_is_skipped_and_chunks_stay_null(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run_job(session_factory, committed_job, None)
    job, repo, embedded, total = await state(session_factory, committed_job)
    assert (job.stage, repo.status, embedded) == (JobStage.DONE, RepoStatus.READY, 0)
    assert total >= 8


# ---- the Celery task ----------------------------------------------------------------------


def use_embedder(
    monkeypatch: pytest.MonkeyPatch, embedder: FakeEmbeddingProvider, **overrides: Any
) -> None:
    monkeypatch.setattr(tasks, "_embedder", lambda redis: embedder)
    monkeypatch.setattr(
        tasks,
        "get_settings",
        lambda: get_settings().model_copy(update={"embed_batch_size": BATCH, **overrides}),
    )


async def run_task(args: list[Any]) -> Any:
    # apply() runs the task eagerly, retries included, on its own event loops.
    return await asyncio.to_thread(lambda: ingest_repo.apply(args=args))


class RecoversAfterOnePause(FakeEmbeddingProvider):
    def __init__(self) -> None:
        super().__init__(fail_after=4, retry_after=900.0)

    async def embed_documents(self, texts: list[str]) -> Any:
        try:
            return await super().embed_documents(texts)
        except Exception:
            self.fail_after = None  # The quota "resets" while the task sleeps
            raise


async def test_the_task_retries_after_a_quota_pause_and_finishes(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embedder = RecoversAfterOnePause()
    use_embedder(monkeypatch, embedder)
    retries: list[dict[str, Any]] = []
    real_retry = ingest_repo.retry

    def spy(*args: Any, **kwargs: Any) -> Any:
        retries.append(kwargs)
        return real_retry(*args, **kwargs)

    monkeypatch.setattr(ingest_repo, "retry", spy)
    await run_task([committed_job])

    job, repo, embedded, total = await state(session_factory, committed_job)
    assert (job.stage, repo.status, embedded == total) == (JobStage.DONE, RepoStatus.READY, True)
    assert len(retries) == 1
    assert retries[0]["args"] == [committed_job, 1]  # One pause counted
    assert 900 <= retries[0]["countdown"] <= 900 * 1.15  # Sized from the throttle's retry-after
    assert len(set(embedder.documents)) == len(embedder.documents) == total


async def test_the_task_gives_up_after_the_pause_budget_but_keeps_the_index(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embedder = FakeEmbeddingProvider(fail_after=0)  # Quota never comes back
    use_embedder(monkeypatch, embedder, embed_max_pauses=2)
    calls: list[int] = []
    real = tasks._process

    async def counted(job_id: int) -> None:
        calls.append(job_id)
        await real(job_id)

    monkeypatch.setattr(tasks, "_process", counted)
    await run_task([committed_job])

    assert len(calls) == 3  # The first try and two pauses, then it stopped
    job, repo, embedded, total = await state(session_factory, committed_job)
    assert (job.stage, job.error_code) == (JobStage.FAILED, "quota_exhausted")
    assert repo.status == RepoStatus.READY and embedded == 0 and total >= 8
    assert "browsed" in (job.error or "")


async def test_quota_pauses_do_not_use_up_the_retries_for_other_errors(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class PausesThenBlips(FakeEmbeddingProvider):
        def __init__(self) -> None:
            super().__init__()
            self.script: list[str] = ["pause", "pause", "pause", "blip", "ok"]

        async def embed_documents(self, texts: list[str]) -> Any:
            step = self.script.pop(0) if self.script[0] != "ok" else "ok"
            if step == "pause":
                self.fail_after = 0
                try:
                    return await super().embed_documents(texts)
                finally:
                    self.fail_after = None
            if step == "blip":
                raise EmbeddingError()
            return await super().embed_documents(texts)

    use_embedder(monkeypatch, PausesThenBlips())
    await run_task([committed_job])
    job, repo, embedded, total = await state(session_factory, committed_job)
    # Three pauses, then a transient error: still retried, because pauses are counted apart.
    assert job.stage == JobStage.DONE and embedded == total and repo.status == RepoStatus.READY


async def test_the_task_retries_a_failing_embedder_then_reports_it_without_losing_the_index(
    committed_job: int,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Broken(FakeEmbeddingProvider):
        async def embed_documents(self, texts: list[str]) -> Any:
            self.batches.append(-1)
            raise EmbeddingError()

    embedder = Broken()
    use_embedder(monkeypatch, embedder)
    await run_task([committed_job])
    assert len(embedder.batches) == tasks.MAX_RETRIES + 1
    job, repo, embedded, total = await state(session_factory, committed_job)
    assert (job.stage, job.error_code) == (JobStage.FAILED, "embedding_failed")
    assert repo.status == RepoStatus.READY and embedded == 0 and total >= 8


@pytest.mark.parametrize(
    ("retry_after", "low", "high"),
    [(0.2, 30, 35), (90, 90, 104), (1234.5, 1235, 1423), (86_400, 1800, 2070)],
)
def test_the_pause_follows_retry_after_within_bounds(
    retry_after: float, low: int, high: int
) -> None:
    for _ in range(50):
        assert low <= pause_seconds(retry_after) <= high


# ---- importing again after an embedding failure ---------------------------------------------


async def test_importing_a_parsed_repo_whose_embedding_failed_resumes_it(
    client: AsyncClient, db_session: AsyncSession, enqueued: list[int]
) -> None:
    with mock_github():
        first = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    repo = await db_session.get(Repository, first.json()["repo_id"])
    job = await db_session.get(IngestionJob, first.json()["job_id"])
    assert repo is not None and job is not None
    repo.status = RepoStatus.READY
    job.stage, job.progress = JobStage.FAILED, 88
    job.error_code, job.error = "embedding_failed", "Search could not be prepared."
    await db_session.flush()

    with mock_github():
        again = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert again.status_code == 200  # The repo is ready to browse; its job was queued again
    await db_session.refresh(job)
    await db_session.refresh(repo)
    assert (job.stage, job.progress, job.error, job.error_code) == (
        JobStage.EMBEDDING,
        88,
        None,
        None,
    )
    assert repo.status == RepoStatus.READY  # Never taken away from the user
    assert enqueued == [job.id, job.id]


async def test_importing_a_finished_repo_still_returns_200_without_queueing(
    client: AsyncClient, db_session: AsyncSession, enqueued: list[int]
) -> None:
    with mock_github():
        first = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    repo = await db_session.get(Repository, first.json()["repo_id"])
    job = await db_session.get(IngestionJob, first.json()["job_id"])
    assert repo is not None and job is not None
    repo.status, job.stage, job.progress = RepoStatus.READY, JobStage.DONE, 100
    await db_session.flush()
    with mock_github():
        again = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert again.status_code == 200 and enqueued == [job.id]


# ---- the embedding policy: tests and the cap stay keyword-only ----------------------------

POLICY_PROJECT = {
    "o-n-ccc/app/a.py": "def fa():\n    return 1\n",
    "o-n-ccc/app/b.py": "def fb():\n    return 2\n\n\ndef fc():\n    return 3\n",
    "o-n-ccc/tests/test_a.py": "from app import a\n\n\ndef test_fa():\n    assert a.fa() == 1\n",
    "o-n-ccc/README.md": "# Demo\n\nHello.\n",
    "o-n-ccc/examples/demo.py": "print('demo')\n",
}


async def keyword_only_paths(
    factory: async_sessionmaker[AsyncSession], repo_id: int
) -> tuple[set[str], set[str]]:
    async with factory() as session:
        rows = (
            await session.execute(
                select(CodeChunk.path, CodeChunk.keyword_only, CodeChunk.embedding).where(
                    CodeChunk.repo_id == repo_id
                )
            )
        ).all()
    only = {path for path, flag, _ in rows if flag}
    embedded = {path for path, _, vector in rows if vector is not None}
    return only, embedded


async def test_test_files_are_stored_but_never_embedded(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], zipball: Any
) -> None:
    zipball.get(ZIP_URL).respond(content=zip_bytes(POLICY_PROJECT))
    embedder = FakeEmbeddingProvider()
    await run_job(session_factory, committed_job, embedder)

    job, repo, embedded, total = await state(session_factory, committed_job)
    only, has_vector = await keyword_only_paths(session_factory, repo.id)
    assert only == {"tests/test_a.py"}
    assert "tests/test_a.py" not in has_vector and "app/a.py" in has_vector
    assert not any("test_fa" in text for text in embedder.documents)
    # The job is complete although one chunk has no vector: it is not waiting for one.
    assert (job.stage, job.progress) == (JobStage.DONE, 100)
    assert embedded == total and total == 5  # the test chunk is not part of the total
    assert (job.chunks_total, job.chunks_keyword_only, job.chunks_capped) == (7, 2, 0)


async def test_the_cap_keeps_source_then_docs_then_examples(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], zipball: Any
) -> None:
    zipball.get(ZIP_URL).respond(content=zip_bytes(POLICY_PROJECT))
    await run_job(session_factory, committed_job, FakeEmbeddingProvider(), embed_max_chunks=4)

    job, repo, embedded, total = await state(session_factory, committed_job)
    only, has_vector = await keyword_only_paths(session_factory, repo.id)
    # Four chunks fit: the three source chunks, then the README. Examples and tests are left.
    assert only == {"tests/test_a.py", "examples/demo.py"}
    assert has_vector == {"app/a.py", "app/b.py", "README.md"}
    assert embedded == total == 4
    assert (job.chunks_total, job.chunks_keyword_only, job.chunks_capped) == (7, 3, 1)


async def test_a_keyword_only_chunk_is_still_found_by_words_and_still_readable(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], zipball: Any
) -> None:
    from app.models import FileNode
    from app.services.files import read_file_text

    zipball.get(ZIP_URL).respond(content=zip_bytes(POLICY_PROJECT))
    await run_job(session_factory, committed_job, FakeEmbeddingProvider())
    _, repo, _, _ = await state(session_factory, committed_job)

    async with session_factory() as session:
        node = await session.scalar(
            select(FileNode).where(FileNode.repo_id == repo.id, FileNode.path == "tests/test_a.py")
        )
        assert node is not None
        text, cut = await read_file_text(session, node)
        assert "assert a.fa() == 1" in text and not cut
        # Full-text search does not need a vector.
        from app.services.retrieval import full_text_search

        hits = await full_text_search(session, repo.id, "test_fa", 5)
        assert [hit.path for hit in hits] == ["tests/test_a.py"]


async def test_a_resumed_job_does_not_embed_keyword_only_chunks(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], zipball: Any
) -> None:
    zipball.get(ZIP_URL).respond(content=zip_bytes(POLICY_PROJECT))
    first = FakeEmbeddingProvider(fail_after=2)
    with pytest.raises(QuotaPaused):
        await run_job(session_factory, committed_job, first)
    second = FakeEmbeddingProvider()
    await run_job(session_factory, committed_job, second)

    _, repo, embedded, total = await state(session_factory, committed_job)
    only, has_vector = await keyword_only_paths(session_factory, repo.id)
    assert only == {"tests/test_a.py"} and "tests/test_a.py" not in has_vector
    assert embedded == total == 5


# ---- reuse: identical text is never embedded twice -----------------------------------------

MODEL = "fake/embed-1"
SECOND_SHA = "d" * 40
SECOND_ZIP = f"https://api.github.com/repos/o/n/zipball/{SECOND_SHA}"


async def new_snapshot(
    factory: async_sessionmaker[AsyncSession], first_job: int, sha: str = SECOND_SHA
) -> tuple[int, int]:
    """A second commit of the same repository, queued. Returns (job id, repo id)."""
    async with factory() as session:
        first = await session.get(IngestionJob, first_job)
        assert first is not None
        old = await session.get(Repository, first.repo_id)
        assert old is not None
        repo = Repository(
            user_id=old.user_id,
            owner=old.owner,
            name=old.name,
            default_branch=old.default_branch,
            commit_sha=sha,
        )
        session.add(repo)
        await session.flush()
        job = IngestionJob(repo_id=repo.id)
        session.add(job)
        await session.commit()
        return job.id, repo.id


async def drop_repo(factory: async_sessionmaker[AsyncSession], repo_id: int) -> None:
    async with factory() as session:
        await session.execute(delete(Repository).where(Repository.id == repo_id))
        await session.commit()


async def stored_vectors(
    factory: async_sessionmaker[AsyncSession], repo_id: int
) -> dict[tuple[str, int], list[float]]:
    async with factory() as session:
        rows = (
            await session.execute(
                select(CodeChunk.path, CodeChunk.start_line, CodeChunk.embedding).where(
                    CodeChunk.repo_id == repo_id, CodeChunk.keyword_only.is_(False)
                )
            )
        ).all()
    return {(path, line): [float(v) for v in vector] for path, line, vector in rows}


async def test_a_second_commit_with_the_same_text_embeds_nothing_new(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], zipball: Any
) -> None:
    zipball.get(SECOND_ZIP).respond(content=zip_bytes(PROJECT))
    first = FakeEmbeddingProvider()
    await run_job(session_factory, committed_job, first, embed_model=MODEL)
    assert first.documents  # The first import really did embed.
    _, first_repo, _, _ = await state(session_factory, committed_job)
    before = await stored_vectors(session_factory, first_repo.id)

    job_id, repo_id = await new_snapshot(session_factory, committed_job)
    try:
        second = FakeEmbeddingProvider()
        await run_job(session_factory, job_id, second, embed_model=MODEL)

        assert second.documents == []  # Nothing went to the provider.
        job, repo, embedded, total = await state(session_factory, job_id)
        assert (job.stage, job.progress) == (JobStage.DONE, 100)
        assert embedded == total and total > 0
        after = await stored_vectors(session_factory, repo.id)
        assert after == before  # The very same vectors, under the new snapshot.
        async with session_factory() as session:
            hashes = list(
                await session.scalars(
                    select(CodeChunk.content_hash).where(
                        CodeChunk.repo_id == repo.id, CodeChunk.keyword_only.is_(False)
                    )
                )
            )
            models = set(
                await session.scalars(
                    select(CodeChunk.embedding_model).where(
                        CodeChunk.repo_id == repo.id, CodeChunk.keyword_only.is_(False)
                    )
                )
            )
        assert all(h and len(h) == 64 for h in hashes) and models == {MODEL}
    finally:
        await drop_repo(session_factory, repo_id)


async def test_only_new_or_changed_chunks_are_embedded_for_a_new_commit(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], zipball: Any
) -> None:
    changed = dict(PROJECT)
    changed["o-n-ccc/web/x.ts"] = "export const x = 2;\nexport const y = 3;\n"
    zipball.get(SECOND_ZIP).respond(content=zip_bytes(changed))
    await run_job(session_factory, committed_job, FakeEmbeddingProvider(), embed_model=MODEL)

    job_id, repo_id = await new_snapshot(session_factory, committed_job)
    try:
        second = FakeEmbeddingProvider()
        await run_job(session_factory, job_id, second, embed_model=MODEL)
        assert len(second.documents) == 1 and "export const y = 3;" in second.documents[0]
        _, _, embedded, total = await state(session_factory, job_id)
        assert embedded == total
    finally:
        await drop_repo(session_factory, repo_id)


async def test_a_vector_is_only_reused_by_the_model_that_made_it(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], zipball: Any
) -> None:
    zipball.get(SECOND_ZIP).respond(content=zip_bytes(PROJECT))
    first = FakeEmbeddingProvider()
    await run_job(session_factory, committed_job, first, embed_model=MODEL)

    job_id, repo_id = await new_snapshot(session_factory, committed_job)
    try:
        second = FakeEmbeddingProvider()
        await run_job(session_factory, job_id, second, embed_model="fake/embed-2")
        assert len(second.documents) == len(first.documents)  # Different model: all again.
    finally:
        await drop_repo(session_factory, repo_id)


async def test_chunks_from_before_reuse_existed_are_not_reused(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession], zipball: Any
) -> None:
    zipball.get(SECOND_ZIP).respond(content=zip_bytes(PROJECT))
    first = FakeEmbeddingProvider()
    await run_job(session_factory, committed_job, first, embed_model=MODEL)
    _, first_repo, _, _ = await state(session_factory, committed_job)
    async with session_factory() as session:  # Make the old rows look like pre-E2 data.
        await session.execute(
            update(CodeChunk)
            .where(CodeChunk.repo_id == first_repo.id)
            .values(content_hash=None, embedding_model=None)
        )
        await session.commit()

    job_id, repo_id = await new_snapshot(session_factory, committed_job)
    try:
        second = FakeEmbeddingProvider()
        await run_job(session_factory, job_id, second, embed_model=MODEL)
        assert len(second.documents) == len(first.documents)
    finally:
        await drop_repo(session_factory, repo_id)


async def test_identical_texts_in_one_batch_are_sent_once(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await run_job(session_factory, committed_job, None)  # Parse only.
    _, repo, _, _ = await state(session_factory, committed_job)
    async with session_factory() as session:
        row = (
            await session.execute(
                select(CodeChunk.file_id, CodeChunk.path, CodeChunk.start_line, CodeChunk.end_line)
                .where(CodeChunk.repo_id == repo.id)
                .limit(1)
            )
        ).one()
        await session.execute(delete(CodeChunk).where(CodeChunk.repo_id == repo.id))
        copy = {
            "repo_id": repo.id,
            "file_id": row.file_id,
            "path": row.path,
            "start_line": 1,
            "end_line": 1,
            "symbol": "same",
            "kind": "function",
            "content": "def same(): ...",
        }
        await session.execute(insert(CodeChunk), [copy, {**copy, "start_line": 2, "end_line": 2}])
        await session.commit()
        provider = FakeEmbeddingProvider()
        result = await embed_pending(session, repo.id, provider, batch_size=10, model=MODEL)
        vectors = list(
            await session.scalars(select(CodeChunk.embedding).where(CodeChunk.repo_id == repo.id))
        )
    assert len(provider.documents) == 1
    assert result.embedded == 2 == result.total
    assert [float(v) for v in vectors[0]] == [float(v) for v in vectors[1]]


def test_the_waiting_message_names_the_limit_and_the_resume_time() -> None:
    from datetime import UTC, datetime

    from app.services.ingestion import WAITING_MESSAGE, waiting_message

    now = datetime(2026, 12, 20, 13, 0, tzinfo=UTC)
    assert waiting_message(QuotaPaused(30, 1, 2), now) == WAITING_MESSAGE
    daily = waiting_message(QuotaPaused(4320, 1, 2, "rpd"), now)
    assert "daily" in daily and "in about 1 hour 12 minutes (around 14:12 UTC)" in daily
    minute = waiting_message(QuotaPaused(45, 1, 2, "rpm"), now)
    assert "daily" not in minute and "in about 1 minute (around 13:00 UTC)" in minute
    assert "in about 2 hours (around 15:00 UTC)" in waiting_message(
        QuotaPaused(7200, 1, 2, "provider"), now
    )


# ---- embedding progress as counts ---------------------------------------------------------


async def test_every_batch_reports_chunks_done_out_of_the_chunks_to_embed(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    events = Events()
    await run_job(session_factory, committed_job, FakeEmbeddingProvider(), events)

    counted = [e for e in events.events if e.chunks_embedded is not None]
    totals = {e.chunks_to_embed for e in counted}
    assert len(totals) == 1 and None not in totals
    (total,) = totals
    done = [e.chunks_embedded for e in counted if e.stage == "embedding"]
    assert done[0] == 0 and done[-1] == total  # Starts at nothing, ends with everything
    assert done == sorted(done) and len(set(done)) == len(done)  # One event per step forward
    assert len(done) > 2  # Several batches, so the count moved before the end

    job, _, embedded, coverage_total = await state(session_factory, committed_job)
    assert (job.chunks_embedded, job.chunks_to_embed) == (total, total)
    assert embedded == coverage_total == total
    assert events.events[-1].stage == "done" and events.events[-1].chunks_embedded == total


async def test_the_pause_notice_keeps_the_counts_so_the_page_can_show_where_it_stopped(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    events = Events()
    with pytest.raises(QuotaPaused):
        await run_job(
            session_factory,
            committed_job,
            FakeEmbeddingProvider(fail_after=6, bucket="rpd", retry_after=600),
            events,
        )
    last = events.events[-1]
    assert last.error_code == "waiting_for_quota" and "daily" in (last.error or "")
    assert last.chunks_embedded == 6 and (last.chunks_to_embed or 0) > 6

    job, _, _, _ = await state(session_factory, committed_job)
    assert (job.chunks_embedded, job.chunks_to_embed) == (
        last.chunks_embedded,
        last.chunks_to_embed,
    )


async def test_a_job_that_embeds_nothing_has_no_counts(
    committed_job: int, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    events = Events()
    await run_job(session_factory, committed_job, None, events)  # No embedding configured
    job, _, _, _ = await state(session_factory, committed_job)
    assert (job.chunks_embedded, job.chunks_to_embed) == (None, None)
    assert all(e.chunks_embedded is None for e in events.events)
