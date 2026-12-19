"""Job progress events, published on Redis pub/sub and relayed to browsers over SSE."""

import json
import logging
from dataclasses import asdict, dataclass

from redis.asyncio import Redis

from app.models import IngestionJob

logger = logging.getLogger("app.progress")


@dataclass(frozen=True)
class JobEvent:
    stage: str
    progress: int
    error_code: str | None = None
    error: str | None = None
    # Embedding progress as counts, because the percentage only moves a few points while
    # embedding. Absent (None) until embedding starts.
    chunks_embedded: int | None = None
    chunks_to_embed: int | None = None

    @property
    def is_final(self) -> bool:
        return self.stage in ("done", "failed")

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @staticmethod
    def from_json(raw: str | bytes) -> "JobEvent":
        return JobEvent(**json.loads(raw))

    def differs_from(self, other: "JobEvent") -> bool:
        """True when something a person would notice is different, ignoring the stage name."""
        return (
            self.error_code != other.error_code
            or self.error != other.error
            or self.chunks_embedded != other.chunks_embedded
            or self.chunks_to_embed != other.chunks_to_embed
        )


def job_event(job: IngestionJob) -> JobEvent:
    """The job's current state as an event: what the database holds, which is the truth."""
    return JobEvent(
        stage=job.stage.value,
        progress=job.progress,
        error_code=job.error_code,
        error=job.error,
        chunks_embedded=job.chunks_embedded,
        chunks_to_embed=job.chunks_to_embed,
    )


def channel(job_id: int) -> str:
    return f"job:{job_id}"


async def publish_event(redis: Redis, job_id: int, event: JobEvent) -> None:
    """Best effort. The database is the source of truth, so a lost event is not an error."""
    try:
        await redis.publish(channel(job_id), event.to_json())
    except Exception:
        logger.warning("could not publish progress", extra={"job_id": job_id})
