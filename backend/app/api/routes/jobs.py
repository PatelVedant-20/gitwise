from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentUser, DbSession, RedisDep, SessionMakerDep
from app.api.responses import error_responses
from app.core.rate_limit import rate_limit
from app.schemas.repo import JobOut
from app.services import repos as repos_service
from app.services.job_events import stream_job_events

router = APIRouter(prefix="/jobs", tags=["jobs"])


class EventStreamResponse(StreamingResponse):
    """Tells OpenAPI the body is `text/event-stream`, not JSON."""

    media_type = "text/event-stream"


@router.get("/{job_id}", response_model=JobOut, responses=error_responses(401, 404, 422))
async def get_job(job_id: int, user: CurrentUser, session: DbSession) -> JobOut:
    """Stage, progress (0 to 100) and error of an import."""
    job = await repos_service.get_job(session, user, job_id)
    return JobOut.model_validate(job)


@router.get(
    "/{job_id}/events",
    response_class=EventStreamResponse,
    dependencies=[Depends(rate_limit("job_events", 30, 60))],
    responses={
        200: {
            "description": (
                "A `text/event-stream`. Each `progress` event carries "
                '`{"stage", "progress", "error_code", "error"}` (see JobOut). The first event '
                "is the current state; the stream ends after `done` or `failed`. Lines "
                "starting with `:` are heartbeats."
            ),
        },
        **error_responses(401, 404, 422, 429),
    },
)
async def job_events(
    job_id: int,
    user: CurrentUser,
    session: DbSession,
    redis: RedisDep,
    maker: SessionMakerDep,
) -> EventStreamResponse:
    """Live progress of an import. Needs `Authorization: Bearer`, so use a fetch-based reader."""
    await repos_service.get_job(session, user, job_id)  # 404 before any streaming starts
    return EventStreamResponse(
        stream_job_events(redis, maker, job_id),
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
