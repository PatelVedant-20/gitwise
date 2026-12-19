"""Server-sent events for one ingestion job.

Order matters: subscribe to Redis first, then read the job from the database. An event
published between the two is then either in the database state or in the subscription,
never lost. Redis is only a speed-up: while quiet, the database is re-checked, so a lost
or never-sent final event cannot leave a client waiting forever.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager

from redis.asyncio import Redis
from redis.asyncio.client import PubSub
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IngestionJob
from app.services.progress import JobEvent, channel, job_event

logger = logging.getLogger("app.job_events")

HEARTBEAT_SECONDS = 15.0
# A job that is still running after this long is surely stuck; let the client reconnect.
MAX_STREAM_SECONDS = 30 * 60

SessionMaker = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def format_event(event: JobEvent) -> str:
    return f"event: progress\ndata: {event.to_json()}\n\n"


def format_heartbeat() -> str:
    return ": heartbeat\n\n"  # A comment line: ignored by clients, keeps proxies awake.


async def current_event(maker: SessionMaker, job_id: int) -> JobEvent | None:
    """The job's state from the database, or None if it no longer exists."""
    async with maker() as session:
        job = await session.get(IngestionJob, job_id)
        if job is None:
            return None
        return job_event(job)


def _is_news(event: JobEvent, last: JobEvent) -> bool:
    """Worth sending: the end, a step forward, or (at the same step) a changed notice or count.

    A lower progress is never news, so an old event that arrives late cannot move the bar back.
    """
    if event.is_final or event.progress > last.progress:
        return True
    return event.progress == last.progress and event.differs_from(last)


async def stream_job_events(
    redis: Redis,
    maker: SessionMaker,
    job_id: int,
    *,
    heartbeat_seconds: float = HEARTBEAT_SECONDS,
    max_seconds: float = MAX_STREAM_SECONDS,
) -> AsyncIterator[str]:
    """Yield SSE text: the current state first, then each newer event, until done or failed."""
    loop = asyncio.get_running_loop()
    pubsub = redis.pubsub()
    try:
        await pubsub.subscribe(channel(job_id))
        first = await current_event(maker, job_id)
        if first is None:
            return
        yield format_event(first)
        if first.is_final:
            return

        last = first
        last_sent = loop.time()
        deadline = last_sent + max_seconds
        while loop.time() < deadline:
            message = await pubsub.get_message(
                ignore_subscribe_messages=True, timeout=heartbeat_seconds
            )
            if message is not None:
                try:
                    event = JobEvent.from_json(message["data"])
                except (ValueError, TypeError):
                    logger.warning("ignoring a malformed progress event", extra={"job_id": job_id})
                    continue
                if _is_news(event, last):
                    last, last_sent = event, loop.time()
                    yield format_event(event)
                    if event.is_final:
                        return
                continue

            if loop.time() - last_sent < heartbeat_seconds:
                continue  # The read returned early (the subscribe acknowledgement).
            # Quiet for a full interval: check the database, then keep the line warm.
            stored = await current_event(maker, job_id)
            if stored is None:
                return
            if _is_news(stored, last):
                last = stored
                yield format_event(stored)
                if stored.is_final:
                    return
            last_sent = loop.time()
            yield format_heartbeat()
    finally:
        # Runs on completion, on a client disconnect (the generator is closed or cancelled)
        # and on errors, so a subscription never outlives its stream.
        try:
            await asyncio.shield(_close(pubsub, job_id))
        except Exception:
            logger.warning("could not close a subscription", extra={"job_id": job_id})


async def _close(pubsub: PubSub, job_id: int) -> None:
    await pubsub.unsubscribe(channel(job_id))
    await pubsub.aclose()
