from fastapi import APIRouter

from app.api.deps import DbSession, RedisDep
from app.api.responses import error_responses
from app.core.errors import AppError
from app.schemas.common import StatusOut
from app.services.health import failing_dependencies

router = APIRouter(tags=["health"])


@router.get("/health", response_model=StatusOut)
async def health() -> StatusOut:
    """The process is up. Checks nothing else."""
    return StatusOut(status="ok")


@router.get("/ready", response_model=StatusOut, responses=error_responses(503))
async def ready(session: DbSession, redis: RedisDep) -> StatusOut:
    """The process can serve traffic: Postgres and Redis both answer."""
    failing = await failing_dependencies(session, redis)
    if failing:
        raise AppError("not_ready", f"Not ready: {', '.join(failing)}.", 503)
    return StatusOut(status="ready")
