"""The commit-history part of the GitHub client: paging, conditional requests, throttling."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx

from app.core.config import Settings
from app.core.errors import AppError
from app.services.github import COMMITS_PER_PAGE, GitHubClient, build_http_client
from app.services.http_cache import CachedResponse, RedisHttpCache, cache_key

SHA = "a" * 40
COMMITS_URL = "https://api.github.com/repos/pallets/flask/commits"
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
SINCE = NOW - timedelta(days=182)


class MemoryCache:
    def __init__(self) -> None:
        self.data: dict[str, CachedResponse] = {}

    async def get(self, key: str) -> CachedResponse | None:
        return self.data.get(key)

    async def set(self, key: str, value: CachedResponse) -> None:
        self.data[key] = value


def item(n: int, *, login: str | None = "ana", parents: int = 1) -> dict[str, object]:
    when = (NOW - timedelta(hours=n)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "sha": f"{n:040x}",
        "commit": {
            "author": {"name": "Ana Git", "date": when},
            "committer": {"name": "GitHub", "date": when},
        },
        "author": {"login": login} if login else None,
        "parents": [{"sha": "p" * 40}] * parents,
    }


def make_client(cache: MemoryCache | None = None) -> GitHubClient:
    return GitHubClient(build_http_client(Settings(github_token="")), cache)  # type: ignore[arg-type]


@respx.mock
async def test_list_commits_parses_authors_dates_and_merges() -> None:
    respx.get(COMMITS_URL).respond(json=[item(1), item(2, login=None), item(3, parents=2)])
    listing = await make_client().list_commits("pallets", "flask", SHA, since=SINCE, max_pages=3)
    assert listing.truncated is False
    assert [(c.author, c.is_merge) for c in listing.commits] == [
        ("ana", False),
        ("Ana Git", False),  # No GitHub account: the git author name is used
        ("ana", True),
    ]
    assert listing.commits[0].committed_at == NOW - timedelta(hours=1)
    assert listing.commits[0].committed_at.tzinfo is not None


@respx.mock
async def test_list_commits_sends_the_window_and_pins_the_sha() -> None:
    route = respx.get(COMMITS_URL).respond(json=[])
    await make_client().list_commits("pallets", "flask", SHA, since=SINCE, max_pages=3)
    params = route.calls.last.request.url.params
    assert params["sha"] == SHA and params["per_page"] == "100" and params["page"] == "1"
    assert datetime.fromisoformat(params["since"]) == SINCE


@respx.mock
async def test_list_commits_follows_pages_until_a_short_one() -> None:
    full = [item(i) for i in range(COMMITS_PER_PAGE)]
    route = respx.get(COMMITS_URL).mock(
        side_effect=[
            httpx.Response(200, json=full),
            httpx.Response(200, json=[item(1000)]),
        ]
    )
    listing = await make_client().list_commits("pallets", "flask", SHA, since=SINCE, max_pages=5)
    assert len(listing.commits) == COMMITS_PER_PAGE + 1 and not listing.truncated
    assert route.call_count == 2


@respx.mock
async def test_list_commits_is_truncated_at_the_page_cap() -> None:
    full = [item(i) for i in range(COMMITS_PER_PAGE)]
    route = respx.get(COMMITS_URL).respond(json=full)
    listing = await make_client().list_commits("pallets", "flask", SHA, since=SINCE, max_pages=2)
    assert route.call_count == 2 and listing.truncated and len(listing.commits) == 200


@respx.mock
async def test_rate_limit_after_the_first_page_keeps_what_was_read() -> None:
    full = [item(i) for i in range(COMMITS_PER_PAGE)]
    respx.get(COMMITS_URL).mock(
        side_effect=[
            httpx.Response(200, json=full),
            httpx.Response(403, headers={"x-ratelimit-remaining": "0"}),
        ]
    )
    listing = await make_client().list_commits("pallets", "flask", SHA, since=SINCE, max_pages=5)
    assert listing.truncated and len(listing.commits) == COMMITS_PER_PAGE


@respx.mock
async def test_rate_limit_on_the_first_page_is_an_error_with_a_retry_time() -> None:
    respx.get(COMMITS_URL).respond(403, headers={"x-ratelimit-remaining": "0", "retry-after": "42"})
    with pytest.raises(AppError) as caught:
        await make_client().list_commits("pallets", "flask", SHA, since=SINCE, max_pages=5)
    assert caught.value.code == "github_rate_limited"
    assert caught.value.headers == {"Retry-After": "42"}


@respx.mock
async def test_a_missing_repo_and_a_bad_payload_are_mapped() -> None:
    respx.get(COMMITS_URL).respond(404)
    with pytest.raises(AppError) as missing:
        await make_client().list_commits("pallets", "flask", SHA, since=SINCE, max_pages=1)
    assert missing.value.code == "repo_not_found"

    respx.get(COMMITS_URL).respond(json={"message": "not a list"})
    with pytest.raises(AppError) as bad:
        await make_client().list_commits("pallets", "flask", SHA, since=SINCE, max_pages=1)
    assert bad.value.code == "github_unavailable"


@respx.mock
async def test_network_errors_are_mapped() -> None:
    respx.get(COMMITS_URL).mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(AppError) as caught:
        await make_client().list_commits("pallets", "flask", SHA, since=SINCE, max_pages=1)
    assert caught.value.code == "github_unavailable"


@respx.mock
async def test_the_second_request_is_conditional_and_a_304_uses_the_cache() -> None:
    cache = MemoryCache()
    route = respx.get(COMMITS_URL).mock(
        side_effect=[
            httpx.Response(200, json=[item(1)], headers={"etag": '"v1"'}),
            httpx.Response(304),
        ]
    )
    client = make_client(cache)
    first = await client.list_commits("pallets", "flask", SHA, since=SINCE, max_pages=1)
    second = await client.list_commits("pallets", "flask", SHA, since=SINCE, max_pages=1)

    assert "if-none-match" not in route.calls[0].request.headers
    assert route.calls[1].request.headers["if-none-match"] == '"v1"'
    assert second.commits == first.commits and len(cache.data) == 1


@respx.mock
async def test_a_changed_resource_replaces_the_cached_copy() -> None:
    cache = MemoryCache()
    respx.get(COMMITS_URL).mock(
        side_effect=[
            httpx.Response(200, json=[item(1)], headers={"etag": '"v1"'}),
            httpx.Response(200, json=[item(2), item(1)], headers={"etag": '"v2"'}),
        ]
    )
    client = make_client(cache)
    await client.list_commits("pallets", "flask", SHA, since=SINCE, max_pages=1)
    updated = await client.list_commits("pallets", "flask", SHA, since=SINCE, max_pages=1)
    assert len(updated.commits) == 2
    assert next(iter(cache.data.values())).etag == '"v2"'


@respx.mock
async def test_responses_without_an_etag_are_not_cached() -> None:
    cache = MemoryCache()
    respx.get(COMMITS_URL).respond(json=[item(1)])
    await make_client(cache).list_commits("pallets", "flask", SHA, since=SINCE, max_pages=1)
    assert cache.data == {}


@respx.mock
async def test_a_304_without_a_cached_copy_is_not_trusted() -> None:
    respx.get(COMMITS_URL).respond(304)
    with pytest.raises(AppError) as caught:
        await make_client(MemoryCache()).list_commits(
            "pallets", "flask", SHA, since=SINCE, max_pages=1
        )
    assert caught.value.code == "github_unavailable"


@respx.mock
async def test_latest_commit_date() -> None:
    route = respx.get(COMMITS_URL).respond(json=[item(5000)])
    when = await make_client().get_latest_commit_date("pallets", "flask", SHA)
    assert when == NOW - timedelta(hours=5000)
    assert route.calls.last.request.url.params["per_page"] == "1"
    respx.get(COMMITS_URL).respond(json=[])
    assert await make_client().get_latest_commit_date("pallets", "flask", SHA) is None


@respx.mock
async def test_get_commit_files() -> None:
    respx.get(f"{COMMITS_URL}/{SHA}").respond(
        json={
            "sha": SHA,
            "files": [
                {"filename": "app/a.py", "status": "modified"},
                {"filename": "app/b.py", "previous_filename": "app/old.py", "status": "renamed"},
            ],
        }
    )
    assert await make_client().get_commit_files("pallets", "flask", SHA) == ["app/a.py", "app/b.py"]


@respx.mock
async def test_get_commit_files_for_a_commit_without_files() -> None:
    respx.get(f"{COMMITS_URL}/{SHA}").respond(json={"sha": SHA})
    assert await make_client().get_commit_files("pallets", "flask", SHA) == []


async def test_sha_must_be_a_full_hex_sha() -> None:
    with pytest.raises(ValueError):
        await make_client().get_commit_files("pallets", "flask", "main")
    with pytest.raises(ValueError):
        await make_client().list_commits("pallets", "flask", "../x", since=SINCE, max_pages=1)


@respx.mock
async def test_requests_carry_the_token_when_configured() -> None:
    route = respx.get(COMMITS_URL).respond(json=[])
    client = GitHubClient(build_http_client(Settings(github_token="ghp_test")))  # type: ignore[arg-type]
    await client.list_commits("pallets", "flask", SHA, since=SINCE, max_pages=1)
    assert route.calls.last.request.headers["authorization"] == "Bearer ghp_test"


# ---- the Redis cache -------------------------------------------------------------------


def test_cache_keys_depend_on_path_and_params_only() -> None:
    assert cache_key("/a", {"x": "1", "y": "2"}) == cache_key("/a", {"y": "2", "x": "1"})
    assert cache_key("/a", {"x": "1"}) != cache_key("/a", {"x": "2"})
    assert cache_key("/a", None) != cache_key("/b", None)


async def test_redis_cache_round_trip_and_ttl(redis_client) -> None:  # type: ignore[no-untyped-def]
    cache = RedisHttpCache(redis_client, ttl_seconds=60)
    key = cache_key("/roundtrip", {"p": "1"})
    assert await cache.get(key) is None
    await cache.set(key, CachedResponse(etag='"e"', body="[1, 2]"))
    assert await cache.get(key) == CachedResponse(etag='"e"', body="[1, 2]")
    assert 0 < await redis_client.ttl("ghcache:" + key) <= 60
    await redis_client.delete("ghcache:" + key)


async def test_a_broken_cache_never_raises() -> None:
    class Broken:
        async def get(self, key: str) -> object:
            raise ConnectionError("redis is down")

        set = get

    cache = RedisHttpCache(Broken())  # type: ignore[arg-type]
    assert await cache.get("k") is None
    await cache.set("k", CachedResponse("e", "b"))
