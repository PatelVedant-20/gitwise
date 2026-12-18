from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from tests.tokens import auth_headers, make_token


async def user_count(session: AsyncSession, github_id: int) -> int:
    count = await session.scalar(select(func.count()).where(User.github_id == github_id))
    return count or 0


async def test_missing_token_is_401(client: AsyncClient) -> None:
    response = await client.get("/api/v1/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"
    assert response.headers["www-authenticate"] == "Bearer"


async def test_bad_tokens_are_401(client: AsyncClient) -> None:
    for token in ("junk", make_token(expires_in=-5), make_token(secret="y" * 64)):
        response = await client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"


async def test_wrong_scheme_is_401(client: AsyncClient) -> None:
    response = await client.get("/api/v1/me", headers={"Authorization": f"Basic {make_token()}"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


async def test_first_request_creates_the_user(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    assert await user_count(db_session, 777) == 0
    response = await client.get("/api/v1/me", headers=auth_headers(github_id=777, login="ada"))
    assert response.status_code == 200
    body = response.json()
    assert body["github_id"] == 777
    assert body["login"] == "ada"
    assert await user_count(db_session, 777) == 1


async def test_second_request_reuses_the_row_and_syncs_profile(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    first = await client.get("/api/v1/me", headers=auth_headers(github_id=778, login="old"))
    second = await client.get("/api/v1/me", headers=auth_headers(github_id=778, login="new"))
    assert first.json()["id"] == second.json()["id"]
    assert second.json()["login"] == "new"
    assert await user_count(db_session, 778) == 1
