import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import redis.asyncio as aioredis
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import get_settings
from app.core.errors import register_error_handlers
from app.core.logging import REQUEST_ID_HEADER, RequestIdMiddleware, configure_logging
from app.core.openapi import add_schemas
from app.db.session import engine
from app.schemas.chat import CitationsEvent, DoneEvent, ErrorEvent, TokenEvent
from app.services.github import GitHubClient, build_http_client
from app.services.rerank import warm_up


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    # One shared client for the process. It pools connections and is safe to share.
    app.state.redis = aioredis.from_url(settings.redis_url, decode_responses=True)
    github_http = build_http_client(settings)
    app.state.github = GitHubClient(github_http)
    # Load the reranker in the background: the API accepts requests while it loads, and a
    # question that arrives sooner just keeps the search order.
    warming = asyncio.create_task(warm_up(settings)) if settings.rerank_enabled else None
    try:
        yield
    finally:
        if warming is not None:
            warming.cancel()
        await github_http.aclose()
        await app.state.redis.aclose()
        await engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging()

    # No interactive docs or schema in production.
    docs_off = settings.is_production
    app = FastAPI(
        title="GitWise API",
        lifespan=lifespan,
        docs_url=None if docs_off else "/docs",
        redoc_url=None if docs_off else "/redoc",
        openapi_url=None if docs_off else "/openapi.json",
    )
    register_error_handlers(app)
    add_schemas(app, [TokenEvent, CitationsEvent, DoneEvent, ErrorEvent])
    app.include_router(api_router)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,  # The JWT travels in the Authorization header, not a cookie.
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[REQUEST_ID_HEADER, "Retry-After"],
    )
    # Added last so it is outermost: every response, including CORS preflights, gets an id.
    app.add_middleware(RequestIdMiddleware)
    return app
