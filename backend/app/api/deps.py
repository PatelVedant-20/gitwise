"""Shared FastAPI dependencies."""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.security import unauthorized, verify_session_token
from app.db.session import async_session_factory, get_db
from app.models import User
from app.services.github import GitHubClient
from app.services.job_events import SessionMaker
from app.services.users import get_or_create_user
from app.workers.queue import EnqueueAnalysis, EnqueueIngest, enqueue_analysis, enqueue_ingest

SettingsDep = Annotated[Settings, Depends(get_settings)]
DbSession = Annotated[AsyncSession, Depends(get_db)]


def get_session_maker() -> SessionMaker:
    """For long-lived responses (SSE): short sessions, never one held for the whole stream."""
    return async_session_factory


SessionMakerDep = Annotated[SessionMaker, Depends(get_session_maker)]


async def get_redis(request: Request) -> Redis:
    """The shared client created in the app lifespan."""
    redis: Redis = request.app.state.redis
    return redis


RedisDep = Annotated[Redis, Depends(get_redis)]


async def get_github(request: Request) -> GitHubClient:
    """The shared GitHub client. Tests replace it with dependency_overrides or respx."""
    github: GitHubClient = request.app.state.github
    return github


GitHubDep = Annotated[GitHubClient, Depends(get_github)]


def get_enqueue_ingest() -> EnqueueIngest:
    """Publishes ingest tasks. Tests override this to record calls instead."""
    return enqueue_ingest


EnqueueDep = Annotated[EnqueueIngest, Depends(get_enqueue_ingest)]


def get_enqueue_analysis() -> EnqueueAnalysis:
    """Publishes analysis tasks. Tests override this to record calls instead."""
    return enqueue_analysis


EnqueueAnalysisDep = Annotated[EnqueueAnalysis, Depends(get_enqueue_analysis)]


# auto_error=False so a missing header gets our error body instead of FastAPI's default.
_bearer = HTTPBearer(auto_error=False, description="Session JWT issued by NextAuth")


async def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    session: DbSession,
    settings: SettingsDep,
) -> User:
    if credentials is None:
        raise unauthorized()
    claims = verify_session_token(credentials.credentials, settings)
    return await get_or_create_user(session, claims)


CurrentUser = Annotated[User, Depends(current_user)]
