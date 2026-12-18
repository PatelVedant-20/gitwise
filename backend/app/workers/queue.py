"""How the API hands work to the workers. Publishing only: no task code is imported."""

import asyncio
from collections.abc import Awaitable, Callable

from app.workers.celery_app import INGEST_QUEUE, celery_app

# Task names are strings so the API never imports worker code.
INGEST_TASK_NAME = "ingest_repo"

EnqueueIngest = Callable[[int], Awaitable[None]]


async def enqueue_ingest(job_id: int) -> None:
    # Publishing uses a blocking Redis client; keep it off the event loop.
    await asyncio.to_thread(
        celery_app.send_task, INGEST_TASK_NAME, args=[job_id], queue=INGEST_QUEUE
    )
