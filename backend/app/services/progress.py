"""Job progress events, published on Redis pub/sub and relayed to browsers over SSE."""

import json
import logging
from dataclasses import asdict, dataclass

from redis.asyncio import Redis

logger = logging.getLogger("app.progress")


@dataclass(frozen=True)
class JobEvent:
    stage: str
    progress: int
    error_code: str | None = None
    error: str | None = None

    @property
    def is_final(self) -> bool:
        return self.stage in ("done", "failed")

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @staticmethod
    def from_json(raw: str | bytes) -> "JobEvent":
        return JobEvent(**json.loads(raw))


def channel(job_id: int) -> str:
    return f"job:{job_id}"


async def publish_event(redis: Redis, job_id: int, event: JobEvent) -> None:
    """Best effort. The database is the source of truth, so a lost event is not an error."""
    try:
        await redis.publish(channel(job_id), event.to_json())
    except Exception:
        logger.warning("could not publish progress", extra={"job_id": job_id})
