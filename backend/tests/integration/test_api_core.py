import pytest
import redis.asyncio as aioredis
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.db.session import get_db
from app.main import create_app


async def test_health(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_ready_when_dependencies_are_up(client: AsyncClient) -> None:
    response = await client.get("/api/v1/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


async def test_ready_fails_when_redis_is_down(app: FastAPI, client: AsyncClient) -> None:
    app.state.redis = aioredis.from_url("redis://localhost:1/0")
    response = await client.get("/api/v1/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "not_ready"
    assert "redis" in body["error"]["message"]
    assert "database" not in body["error"]["message"]


async def test_ready_fails_when_database_is_down(app: FastAPI, client: AsyncClient) -> None:
    engine = create_async_engine(
        "postgresql+asyncpg://nobody:nobody@localhost:1/none", poolclass=NullPool
    )

    async def broken_db() -> object:
        async with AsyncSession(engine) as session:
            yield session

    app.dependency_overrides[get_db] = broken_db
    response = await client.get("/api/v1/ready")
    assert response.status_code == 503
    assert "database" in response.json()["error"]["message"]
    await engine.dispose()


async def test_request_id_is_generated_and_echoed(client: AsyncClient) -> None:
    generated = await client.get("/api/v1/health")
    assert generated.headers["X-Request-ID"]

    echoed = await client.get("/api/v1/health", headers={"X-Request-ID": "abc-123"})
    assert echoed.headers["X-Request-ID"] == "abc-123"

    # Header injection attempts and oversized values are replaced, not echoed.
    replaced = await client.get("/api/v1/health", headers={"X-Request-ID": "x" * 500})
    assert replaced.headers["X-Request-ID"] != "x" * 500


async def test_unknown_route_uses_error_shape(client: AsyncClient) -> None:
    response = await client.get("/api/v1/nope")
    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found", "message": "Not Found"}}


async def test_unhandled_exception_uses_error_shape(app: FastAPI, client: AsyncClient) -> None:
    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret detail")

    response = await client.get("/boom")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "secret detail" not in response.text
    assert response.headers["X-Request-ID"]


async def test_cors_allows_configured_origin(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health", headers={"Origin": "http://localhost:3000"})
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    other = await client.get("/api/v1/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in other.headers


def test_docs_are_disabled_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "production")
    get_settings.cache_clear()
    try:
        app = create_app()
        assert app.docs_url is None
        assert app.openapi_url is None
    finally:
        get_settings.cache_clear()
