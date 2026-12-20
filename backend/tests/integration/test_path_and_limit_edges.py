"""Path traversal on the files endpoint, and the edges of every rate limit."""

import asyncio
from pathlib import Path

import pytest
import redis.asyncio as aioredis
from fastapi import Depends, FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.file_text import InvalidPath, validate_repo_path
from app.core.config import get_settings
from app.core.rate_limit import _hit, rate_limit
from app.models import Repository, RepoStatus, User, UserRepo
from tests.indexing import index_directory
from tests.sample_repo import build_sample_repo
from tests.tokens import auth_headers

ME = auth_headers(github_id=8001, login="walker")


@pytest.fixture
async def indexed(db_session: AsyncSession, tmp_path: Path) -> tuple[int, Path]:
    """The sample repo, indexed and READY, linked to the user in ME. Returns (repo id, folder)."""
    user = User(github_id=8001, login="walker")
    db_session.add(user)
    await db_session.flush()
    repo = Repository(
        owner="o", name="walk", default_branch="main", commit_sha="a" * 40, status=RepoStatus.READY
    )
    db_session.add(repo)
    await db_session.flush()
    db_session.add(UserRepo(user_id=user.id, repo_id=repo.id))
    await db_session.flush()
    root = build_sample_repo(tmp_path / "repo")
    await index_directory(db_session, repo.id, root)
    return repo.id, root


def url(repo_id: int, what: str) -> str:
    return f"/api/v1/repos/{repo_id}/{what}"


# ---- path traversal -------------------------------------------------------------------------

# Rejected by the path check itself (422), before any lookup.
UNSAFE = [
    "../app/service.py",
    "app/../../etc/passwd",
    "....//....//etc/passwd",
    "app/service.py/",
    "app/service.py/..",
    "/",
    "//",
    ".",
    "..",
    "./",
    "../",
    "~/../etc/passwd",
    "file:///etc/passwd",
    "app\\..\\service.py",
    "\\\\server\\share\\file",
    "C:\\Windows\\win.ini",
    "c:/windows/win.ini",
    "app/service.py\x00",
    "app/\x00/service.py",
    "app/service.py\r\n",
    "app/\tservice.py",
    "app/\x7fservice.py",
]

# Not a traversal, only a name that does not exist. The lookup is an exact match in the
# database, so each is a plain 404.
UNKNOWN = [
    ".git/config",
    ".env",
    "app/service.py ",
    " app/service.py",
    "APP/SERVICE.PY",
    "app/service.py%00.txt",
    "%2e%2e/secret",
    "%252e%252e/secret",
    "app/service.py::$DATA",
    "app/service.py.",
    "app/Service.py",
    "\uff0e\uff0e/secret",  # fullwidth dots
    "app/service\u202e.py",
    "con",
    "nul",
    "..a/b",
    "a../b",
    "app/*",
    "app/?",
    "app/[a-z]*.py",
]

PASSWD = ("root:x:0:0", "[extensions]", "BEGIN RSA", "AUTH_SECRET")


@pytest.mark.parametrize("path", UNSAFE)
async def test_an_unsafe_path_is_422_and_never_looked_up(
    client: AsyncClient,
    indexed: tuple[int, Path],
    path: str,
) -> None:
    response = await client.get(url(indexed[0], "files"), params={"path": path}, headers=ME)
    assert response.status_code == 422, path
    assert not any(marker in response.text for marker in PASSWD)


@pytest.mark.parametrize("path", UNKNOWN)
async def test_an_odd_but_safe_name_is_a_plain_404(
    client: AsyncClient,
    indexed: tuple[int, Path],
    path: str,
) -> None:
    response = await client.get(url(indexed[0], "files"), params={"path": path}, headers=ME)
    assert response.status_code == 404, path
    assert response.json()["error"]["code"] == "not_found"
    assert not any(marker in response.text for marker in PASSWD)


@pytest.mark.parametrize(
    "raw",
    [
        "%2e%2e%2fsecret",
        "%2e%2e/%2e%2e/etc/passwd",
        "..%2f..%2fetc%2fpasswd",
        "%2e%2e%5csecret",
        "app%2fservice.py%00",
        "app%2f%2e%2e%2fservice.py",
        "%00",
        "%2f",
        "%5c",
    ],
)
async def test_encoded_forms_written_into_the_url_are_decoded_once_then_rejected(
    client: AsyncClient,
    indexed: tuple[int, Path],
    raw: str,
) -> None:
    response = await client.get(url(indexed[0], "files") + f"?path={raw}", headers=ME)
    assert response.status_code in (404, 422), raw
    assert response.status_code != 200
    assert not any(marker in response.text for marker in PASSWD)


async def test_traversal_in_the_url_path_never_reaches_a_route(
    client: AsyncClient,
    indexed: tuple[int, Path],
) -> None:
    repo_id = indexed[0]
    for tail in ("/../../etc/passwd", "/%2e%2e/%2e%2e/etc/passwd", f"/{repo_id}/../1/files"):
        response = await client.get(f"/api/v1/repos/{repo_id}{tail}", headers=ME)
        assert response.status_code in (404, 405, 422), tail
        assert "root:x" not in response.text


async def test_the_longest_allowed_path_is_a_404_and_one_more_is_a_422(
    client: AsyncClient,
    indexed: tuple[int, Path],
) -> None:
    longest = "a/" * 511 + "b"  # 1,023 characters
    at_limit = "a" * 1024
    over = "a" * 1025
    for path, status in ((longest, 404), (at_limit, 404), (over, 422)):
        response = await client.get(url(indexed[0], "files"), params={"path": path}, headers=ME)
        assert response.status_code == status, len(path)


async def test_the_graph_folder_filter_is_data_never_a_path(
    client: AsyncClient,
    indexed: tuple[int, Path],
) -> None:
    for folder in ("../..", "/etc", "..\\..", "\x00", "%2e%2e", "a" * 5000):
        response = await client.get(url(indexed[0], "graph"), params={"expand": folder}, headers=ME)
        assert response.status_code in (200, 422), folder
        assert not any(marker in response.text for marker in PASSWD)


@pytest.mark.parametrize("path", UNSAFE)
def test_the_shared_path_check_refuses_every_unsafe_path(path: str) -> None:
    with pytest.raises(InvalidPath):
        validate_repo_path(path)


@pytest.mark.parametrize(
    "path", ["app/service.py", "a", "a/b/c.d.e", ".github/workflows/ci.yml", "a b/c d.py", "ü/é.py"]
)
def test_the_shared_path_check_allows_ordinary_paths(path: str) -> None:
    assert validate_repo_path(path) == path


# ---- rate limits ----------------------------------------------------------------------------

SETTINGS = get_settings()
LIMITED = [
    # (name in Redis, method, route, limit)
    ("repo_read", "get", "/api/v1/repos/1/tree", SETTINGS.read_rate_limit),
    ("chat", "post", "/api/v1/repos/1/chat", SETTINGS.chat_rate_limit),
    ("explain", "post", "/api/v1/repos/1/explain", SETTINGS.explain_rate_limit),
    ("job_events", "get", "/api/v1/jobs/1/events", 30),
    ("import", "post", "/api/v1/repos", SETTINGS.import_rate_limit),
    ("repo_unlink", "delete", "/api/v1/repos/1", 30),
    ("analysis_run", "post", "/api/v1/repos/1/analysis", SETTINGS.analysis_rate_limit),
]
BODIES = {
    "/api/v1/repos/1/chat": {"message": "hi"},
    "/api/v1/repos/1/explain": {"path": "a.py"},
    "/api/v1/repos": {"url": "https://github.com/a/b"},
}


async def user_id(session: AsyncSession, github_id: int) -> int:
    found = await session.scalar(select(User.id).where(User.github_id == github_id))
    assert found is not None
    return found


async def call(client: AsyncClient, method: str, route: str, headers: dict[str, str]) -> int:
    body = BODIES.get(route)
    response = await client.request(method, route, headers=headers, json=body)
    return response.status_code


@pytest.mark.parametrize(("name", "method", "route", "limit"), LIMITED)
async def test_each_limit_blocks_at_exactly_its_number(
    client: AsyncClient,
    db_session: AsyncSession,
    redis_client: aioredis.Redis,
    name: str,
    method: str,
    route: str,
    limit: int,
) -> None:
    headers = auth_headers(github_id=8100, login="limiter")
    me = await client.get("/api/v1/me", headers=headers)
    uid = me.json()["id"]
    key = f"rl:{name}:{uid}"

    await redis_client.set(key, limit - 1, ex=60)  # One call left in this window
    assert await call(client, method, route, headers) != 429, name

    blocked = await client.request(method, route, headers=headers, json=BODIES.get(route))
    assert blocked.status_code == 429, name  # The one after it is over the limit
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(blocked.headers["retry-after"]) <= 3600


async def test_a_limit_is_per_user_and_per_name(
    client: AsyncClient, redis_client: aioredis.Redis
) -> None:
    first = auth_headers(github_id=8101, login="a")
    second = auth_headers(github_id=8102, login="b")
    uid = (await client.get("/api/v1/me", headers=first)).json()["id"]
    await redis_client.set(f"rl:repo_read:{uid}", 10_000, ex=60)

    assert (await client.get("/api/v1/repos/1/tree", headers=first)).status_code == 429
    # Same limit name, shared by the read routes
    assert (await client.get("/api/v1/repos/1/graph", headers=first)).status_code == 429
    # Another user is unaffected
    assert (await client.get("/api/v1/repos/1/tree", headers=second)).status_code != 429
    # A different limit name is unaffected
    assert (await client.get("/api/v1/repos", headers=first)).status_code == 200


async def test_requests_without_a_session_do_not_use_up_anyones_limit(
    client: AsyncClient, redis_client: aioredis.Redis
) -> None:
    for _ in range(5):
        assert (await client.get("/api/v1/repos/1/tree")).status_code == 401
        assert (
            await client.get("/api/v1/repos/1/tree", headers={"Authorization": "Bearer x"})
        ).status_code == 401
    assert [key async for key in redis_client.scan_iter("rl:*")] == []


async def test_a_refused_request_still_counts(
    client: AsyncClient, redis_client: aioredis.Redis
) -> None:
    """A client cannot probe for free: invalid and not-found calls use the limit as well."""
    headers = auth_headers(github_id=8103, login="prober")
    uid = (await client.get("/api/v1/me", headers=headers)).json()["id"]
    for _ in range(3):
        assert (await client.get("/api/v1/repos/999999/tree", headers=headers)).status_code == 404
    assert int(await redis_client.get(f"rl:repo_read:{uid}")) == 3  # type: ignore[arg-type]


async def test_parallel_calls_cannot_slip_past_the_limit(redis_client: aioredis.Redis) -> None:
    """Counting is one atomic step, so 40 calls at once see the counts 1 to 40 exactly once."""
    results = await asyncio.gather(*[_hit(redis_client, "rl:burst:1", 60) for _ in range(40)])
    assert sorted(count for count, _ in results) == list(range(1, 41))
    assert 0 < await redis_client.ttl("rl:burst:1") <= 60


async def test_the_window_reopens_when_it_expires(
    app: FastAPI, client: AsyncClient, redis_client: aioredis.Redis
) -> None:
    @app.get("/short", dependencies=[Depends(rate_limit("short", 1, 1))])
    async def short() -> dict[str, bool]:
        return {"ok": True}

    headers = auth_headers(github_id=8105, login="short")
    assert (await client.get("/short", headers=headers)).status_code == 200
    blocked = await client.get("/short", headers=headers)
    assert blocked.status_code == 429 and blocked.headers["retry-after"] == "1"
    await asyncio.sleep(1.2)
    assert (await client.get("/short", headers=headers)).status_code == 200


async def test_a_counter_that_lost_its_expiry_is_given_one_again(
    app: FastAPI, client: AsyncClient, redis_client: aioredis.Redis
) -> None:
    """If something left a counter with no TTL, the next call must not leave a user blocked
    for ever."""

    @app.get("/stuck", dependencies=[Depends(rate_limit("stuck", 1, 60))])
    async def stuck() -> dict[str, bool]:
        return {"ok": True}

    headers = auth_headers(github_id=8106, login="stuck")
    uid = (await client.get("/api/v1/me", headers=headers)).json()["id"]
    await redis_client.set(f"rl:stuck:{uid}", 5)  # No expiry
    assert await redis_client.ttl(f"rl:stuck:{uid}") == -1
    response = await client.get("/stuck", headers=headers)
    assert response.status_code == 429
    assert 0 < await redis_client.ttl(f"rl:stuck:{uid}") <= 60


async def test_a_redis_outage_is_an_error_response_not_a_hang_or_a_free_pass(
    app: FastAPI, client: AsyncClient
) -> None:
    class Broken:
        def pipeline(self, *args: object, **kwargs: object) -> object:
            raise aioredis.ConnectionError("down")

    headers = auth_headers(github_id=8107, login="outage")
    await client.get("/api/v1/me", headers=headers)
    app.state.redis = Broken()
    response = await asyncio.wait_for(
        client.get("/api/v1/repos/1/tree", headers=headers), timeout=5
    )
    assert response.status_code >= 500
    assert response.json()["error"]["code"]
    assert "down" not in response.text  # The internal message is not shown
