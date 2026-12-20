"""Shared FastAPI dependencies."""

from typing import Annotated

from fastapi import Depends, Path, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.security import unauthorized, verify_session_token
from app.db.session import async_session_factory, get_db
from app.models import User
from app.services.embeddings import EmbeddingProvider, build_embedder
from app.services.github import GitHubClient
from app.services.job_events import SessionMaker
from app.services.llm import LLMClient, build_llm
from app.services.throttle import Throttle, limits_from_settings
from app.services.users import get_or_create_user
from app.workers.queue import EnqueueAnalysis, EnqueueIngest, enqueue_analysis, enqueue_ingest

# Ids are 32 bit integers in the database. A larger number in a URL would reach the query and
# come back as a server error, so it is refused here as a validation error instead.
INT32_MAX = 2**31 - 1
RepoId = Annotated[int, Path(ge=1, le=INT32_MAX)]
JobId = Annotated[int, Path(ge=1, le=INT32_MAX)]
SessionId = Annotated[int, Path(ge=1, le=INT32_MAX)]
PageOffset = Annotated[int, Query(ge=0, le=INT32_MAX)]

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


def get_llm(settings: SettingsDep, redis: RedisDep) -> LLMClient:
    """The model client, throttled per provider. Tests override this with a fake completer."""
    return build_llm(settings, Throttle(redis, limits_from_settings(settings)))


LlmDep = Annotated[LLMClient, Depends(get_llm)]


def get_embedder(settings: SettingsDep, redis: RedisDep) -> EmbeddingProvider | None:
    """The embedding provider, or None when EMBED_MODEL is not set (text search only)."""
    if not settings.embed_model:
        return None
    return build_embedder(settings, Throttle(redis, limits_from_settings(settings)))


EmbedderDep = Annotated[EmbeddingProvider | None, Depends(get_embedder)]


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
