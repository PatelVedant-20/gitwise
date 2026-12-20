import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
import redis.asyncio as aioredis
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IngestionJob, JobStage, Repository, RepoStatus, User, UserRepo
from app.services.job_events import format_heartbeat, stream_job_events
from app.services.progress import JobEvent, channel, publish_event
from tests.tokens import auth_headers

ME = auth_headers(github_id=801, login="streamer")
OTHER = auth_headers(github_id=802, login="other")


async def make_job(
    session: AsyncSession, stage: JobStage = JobStage.QUEUED, progress: int = 0
) -> tuple[IngestionJob, Repository, User]:
    user = User(github_id=801, login="streamer")
    session.add(user)
    await session.flush()
    repo = Repository(
        owner="o", name="n", default_branch="main", commit_sha="a" * 40, status=RepoStatus.INDEXING
    )
    session.add(repo)
    await session.flush()
    session.add(UserRepo(user_id=user.id, repo_id=repo.id))
    job = IngestionJob(repo_id=repo.id, stage=stage, progress=progress)
    session.add(job)
    await session.flush()
    return job, repo, user


@pytest.fixture
def maker(db_session: AsyncSession):  # type: ignore[no-untyped-def]
    @asynccontextmanager
    async def shared() -> AsyncIterator[AsyncSession]:
        yield db_session

    return shared


def parse(chunk: str) -> JobEvent:
    assert chunk.startswith("event: progress\ndata: ") and chunk.endswith("\n\n")
    return JobEvent.from_json(chunk.split("data: ", 1)[1].strip())


async def subscribers(redis: aioredis.Redis, job_id: int) -> int:
    counts = await redis.pubsub_numsub(channel(job_id))
    return int(counts[0][1])


# ---- the stream ------------------------------------------------------------------------


async def test_sends_current_state_first_then_events_in_order_until_done(
    db_session: AsyncSession,
    maker,
    redis_client: aioredis.Redis,  # type: ignore[no-untyped-def]
) -> None:
    job, _, _ = await make_job(db_session, JobStage.DOWNLOADING, 5)
    stream = stream_job_events(redis_client, maker, job.id, heartbeat_seconds=5)

    first = parse(await anext(stream))
    assert (first.stage, first.progress) == ("downloading", 5)
    assert await subscribers(redis_client, job.id) == 1

    for stage, progress in [("parsing", 20), ("parsing", 50), ("embedding", 90), ("done", 100)]:
        await publish_event(redis_client, job.id, JobEvent(stage, progress))
    received = [parse(chunk) async for chunk in stream]

    assert [(e.stage, e.progress) for e in received] == [
        ("parsing", 20),
        ("parsing", 50),
        ("embedding", 90),
        ("done", 100),
    ]
    # The stream closed itself after the final event and left nothing subscribed.
    assert await subscribers(redis_client, job.id) == 0


async def test_events_that_are_not_newer_are_dropped(
    db_session: AsyncSession,
    maker,
    redis_client: aioredis.Redis,  # type: ignore[no-untyped-def]
) -> None:
    job, _, _ = await make_job(db_session, JobStage.PARSING, 50)
    stream = stream_job_events(redis_client, maker, job.id, heartbeat_seconds=5)
    await anext(stream)
    for stage, progress in [("parsing", 50), ("parsing", 30), ("parsing", 60), ("done", 100)]:
        await publish_event(redis_client, job.id, JobEvent(stage, progress))
    received = [parse(chunk) async for chunk in stream]
    assert [e.progress for e in received] == [60, 100]


async def test_counts_and_notices_at_the_same_progress_are_sent_once_each(
    db_session: AsyncSession,
    maker,
    redis_client: aioredis.Redis,  # type: ignore[no-untyped-def]
) -> None:
    job, _, _ = await make_job(db_session, JobStage.EMBEDDING, 86)
    stream = stream_job_events(redis_client, maker, job.id, heartbeat_seconds=5)
    await anext(stream)
    waiting = "Paused: the free daily AI limit is used up."
    events = [
        JobEvent("embedding", 86, None, None, 0, 900),  # The start: a count appears
        JobEvent("embedding", 86, None, None, 0, 900),  # Exactly the same: dropped
        JobEvent("embedding", 86, None, None, 50, 900),  # Same percentage, more chunks
        JobEvent("embedding", 86, "waiting_for_quota", waiting, 50, 900),  # A pause notice
        JobEvent("embedding", 85, None, None, 10, 900),  # Older: never moves the bar back
        JobEvent("embedding", 86, None, None, 100, 900),  # Resumed and cleared
        JobEvent("done", 100, None, None, 900, 900),
    ]
    for event in events:
        await publish_event(redis_client, job.id, event)
    received = [parse(chunk) async for chunk in stream]
    assert [(e.chunks_embedded, e.error_code) for e in received] == [
        (0, None),
        (50, None),
        (50, "waiting_for_quota"),
        (100, None),
        (900, None),
    ]
    assert received[2].error == waiting and received[0].chunks_to_embed == 900


async def test_the_first_event_carries_the_stored_counts(
    db_session: AsyncSession,
    maker,
    redis_client: aioredis.Redis,  # type: ignore[no-untyped-def]
) -> None:
    job, _, _ = await make_job(db_session, JobStage.EMBEDDING, 88)
    job.chunks_embedded, job.chunks_to_embed = 412, 900
    await db_session.flush()
    stream = stream_job_events(redis_client, maker, job.id, heartbeat_seconds=5)
    first = parse(await anext(stream))
    assert (first.chunks_embedded, first.chunks_to_embed) == (412, 900)
    await stream.aclose()


def test_an_old_event_without_counts_still_reads() -> None:
    event = JobEvent.from_json(
        '{"stage": "parsing", "progress": 30, "error_code": null, "error": null}'
    )
    assert (event.chunks_embedded, event.chunks_to_embed) == (None, None)


async def test_a_failed_event_carries_the_safe_error_and_ends_the_stream(
    db_session: AsyncSession,
    maker,
    redis_client: aioredis.Redis,  # type: ignore[no-untyped-def]
) -> None:
    job, _, _ = await make_job(db_session, JobStage.PARSING, 40)
    stream = stream_job_events(redis_client, maker, job.id, heartbeat_seconds=5)
    await anext(stream)
    await publish_event(
        redis_client, job.id, JobEvent("failed", 40, "repo_too_large", "Too many files.")
    )
    [event] = [parse(chunk) async for chunk in stream]
    assert (event.stage, event.error_code, event.error) == (
        "failed",
        "repo_too_large",
        "Too many files.",
    )


@pytest.mark.parametrize(("stage", "progress"), [(JobStage.DONE, 100), (JobStage.FAILED, 30)])
async def test_a_finished_job_sends_one_event_and_closes(
    db_session: AsyncSession,
    maker,
    redis_client: aioredis.Redis,  # type: ignore[no-untyped-def]
    stage: JobStage,
    progress: int,
) -> None:
    job, _, _ = await make_job(db_session, stage, progress)
    chunks = [chunk async for chunk in stream_job_events(redis_client, maker, job.id)]
    assert len(chunks) == 1
    assert parse(chunks[0]).stage == stage.value
    assert await subscribers(redis_client, job.id) == 0


async def test_an_unknown_job_closes_without_events(
    maker,
    redis_client: aioredis.Redis,  # type: ignore[no-untyped-def]
) -> None:
    assert [c async for c in stream_job_events(redis_client, maker, 123456)] == []
    assert await subscribers(redis_client, 123456) == 0


async def test_heartbeats_keep_the_line_warm(
    db_session: AsyncSession,
    maker,
    redis_client: aioredis.Redis,  # type: ignore[no-untyped-def]
) -> None:
    job, _, _ = await make_job(db_session, JobStage.PARSING, 10)
    stream = stream_job_events(redis_client, maker, job.id, heartbeat_seconds=0.2)
    await anext(stream)
    assert await anext(stream) == format_heartbeat() == ": heartbeat\n\n"
    assert await anext(stream) == ": heartbeat\n\n"
    await stream.aclose()
    assert await subscribers(redis_client, job.id) == 0


async def test_a_lost_final_event_is_recovered_from_the_database(
    db_session: AsyncSession,
    maker,
    redis_client: aioredis.Redis,  # type: ignore[no-untyped-def]
) -> None:
    job, _, _ = await make_job(db_session, JobStage.PARSING, 10)
    stream = stream_job_events(redis_client, maker, job.id, heartbeat_seconds=0.2)
    await anext(stream)
    # The worker finished but its Redis publish never arrived.
    job.stage, job.progress = JobStage.DONE, 100
    await db_session.flush()
    rest = [parse(chunk) async for chunk in stream if not chunk.startswith(":")]
    assert [(e.stage, e.progress) for e in rest] == [("done", 100)]


async def test_malformed_messages_are_ignored(
    db_session: AsyncSession,
    maker,
    redis_client: aioredis.Redis,  # type: ignore[no-untyped-def]
) -> None:
    job, _, _ = await make_job(db_session, JobStage.PARSING, 10)
    stream = stream_job_events(redis_client, maker, job.id, heartbeat_seconds=5)
    await anext(stream)
    await redis_client.publish(channel(job.id), "not json")
    await redis_client.publish(channel(job.id), json.dumps({"unexpected": 1}))
    await publish_event(redis_client, job.id, JobEvent("done", 100))
    assert [parse(c).stage async for c in stream] == ["done"]


# ---- disconnects -----------------------------------------------------------------------


async def test_closing_the_stream_releases_the_subscription(
    db_session: AsyncSession,
    maker,
    redis_client: aioredis.Redis,  # type: ignore[no-untyped-def]
) -> None:
    job, _, _ = await make_job(db_session, JobStage.PARSING, 10)
    stream = stream_job_events(redis_client, maker, job.id, heartbeat_seconds=5)
    await anext(stream)
    assert await subscribers(redis_client, job.id) == 1
    await stream.aclose()  # What the server does when the client goes away
    assert await subscribers(redis_client, job.id) == 0


async def test_cancelling_a_waiting_stream_releases_the_subscription(
    db_session: AsyncSession,
    maker,
    redis_client: aioredis.Redis,  # type: ignore[no-untyped-def]
) -> None:
    job, _, _ = await make_job(db_session, JobStage.PARSING, 10)

    async def consume() -> None:
        async for _ in stream_job_events(redis_client, maker, job.id, heartbeat_seconds=30):
            pass

    task = asyncio.create_task(consume())
    for _ in range(50):  # Wait until it is subscribed and idle.
        if await subscribers(redis_client, job.id) == 1:
            break
        await asyncio.sleep(0.05)
    assert await subscribers(redis_client, job.id) == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    for _ in range(50):
        if await subscribers(redis_client, job.id) == 0:
            break
        await asyncio.sleep(0.05)
    assert await subscribers(redis_client, job.id) == 0


async def test_many_disconnects_do_not_leak_connections(
    db_session: AsyncSession,
    maker,
    redis_client: aioredis.Redis,  # type: ignore[no-untyped-def]
) -> None:
    async def subscribed_clients() -> int:
        clients = await redis_client.client_list()
        return sum(1 for c in clients if "subscribe" in c.get("cmd", ""))

    # Counted against what was there before: a developer's own worker or API on the same Redis
    # server holds a subscription too, and is not ours to count.
    already = await subscribed_clients()
    job, _, _ = await make_job(db_session, JobStage.PARSING, 10)
    for _ in range(25):
        stream = stream_job_events(redis_client, maker, job.id, heartbeat_seconds=5)
        await anext(stream)
        await stream.aclose()
    assert await subscribers(redis_client, job.id) == 0
    assert await subscribed_clients() == already


# ---- the endpoint ----------------------------------------------------------------------


async def test_endpoint_headers_and_a_complete_stream(
    client: AsyncClient, db_session: AsyncSession, redis_client: aioredis.Redis
) -> None:
    job, _, _ = await make_job(db_session, JobStage.DOWNLOADING, 5)

    async def publish_later() -> None:
        for _ in range(100):  # Wait for the endpoint to subscribe.
            if await subscribers(redis_client, job.id) == 1:
                break
            await asyncio.sleep(0.02)
        for stage, progress in [("parsing", 40), ("embedding", 90), ("done", 100)]:
            await publish_event(redis_client, job.id, JobEvent(stage, progress))

    publisher = asyncio.create_task(publish_later())
    response = await client.get(f"/api/v1/jobs/{job.id}/events", headers=ME)
    await publisher

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    events = [
        JobEvent.from_json(block.split("data: ", 1)[1])
        for block in response.text.strip().split("\n\n")
        if block.startswith("event: progress")
    ]
    assert [(e.stage, e.progress) for e in events] == [
        ("downloading", 5),
        ("parsing", 40),
        ("embedding", 90),
        ("done", 100),
    ]
    assert await subscribers(redis_client, job.id) == 0


async def test_endpoint_requires_a_session(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/jobs/1/events")).status_code == 401


async def test_endpoint_hides_other_users_jobs_with_404(
    client: AsyncClient, db_session: AsyncSession, redis_client: aioredis.Redis
) -> None:
    job, _, _ = await make_job(db_session, JobStage.PARSING, 10)
    response = await client.get(f"/api/v1/jobs/{job.id}/events", headers=OTHER)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    assert await subscribers(redis_client, job.id) == 0  # No stream was ever opened


async def test_endpoint_follows_the_same_rules_as_get_job_for_ready_repos(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    job, repo, _ = await make_job(db_session, JobStage.DONE, 100)
    repo.status = RepoStatus.READY
    await db_session.flush()
    response = await client.get(f"/api/v1/jobs/{job.id}/events", headers=OTHER)
    assert response.status_code == 200
    assert parse(response.text).stage == "done"


async def test_openapi_documents_the_stream(client: AsyncClient) -> None:
    schema = (await client.get("/openapi.json")).json()
    operation = schema["paths"]["/api/v1/jobs/{job_id}/events"]["get"]
    assert "text/event-stream" in operation["responses"]["200"]["content"]
    assert "404" in operation["responses"]
