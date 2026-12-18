import asyncio
import json

import httpx
import pytest
import respx

from app.analysis.registry import (
    CIRCUIT_BREAKER_FAILURES,
    MAX_RESPONSE_BYTES,
    NPM_URL,
    PYPI_URL,
    RedisVersionCache,
    RegistryClient,
    normalize,
    registry_client,
)


class MemoryCache:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.reads = 0

    async def get(self, key: str) -> str | None:
        self.reads += 1
        return self.data.get(key)

    async def set(self, key: str, version: str) -> None:
        self.data[key] = version


def client(cache: MemoryCache | None = None) -> RegistryClient:
    http = httpx.AsyncClient(timeout=2.0, follow_redirects=False)
    return RegistryClient(http, cache)


def npm(name: str, version: str = "1.0.0") -> respx.Route:
    return respx.get(f"{NPM_URL}/{name}/latest").respond(json={"name": name, "version": version})


def pypi(name: str, version: str = "1.0.0") -> respx.Route:
    return respx.get(f"{PYPI_URL}/{name}/json").respond(
        json={"info": {"name": name, "version": version}, "releases": {}}
    )


# ---- names -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ecosystem", "name", "expected"),
    [
        ("npm", "react", "react"),
        ("npm", "@types/node", "@types/node"),
        ("npm", "lodash.merge", "lodash.merge"),
        ("npm", "left-pad", "left-pad"),
        ("pypi", "Flask", "flask"),
        ("pypi", "typing_extensions", "typing-extensions"),
        ("pypi", "zope.interface", "zope-interface"),
        ("pypi", "A--b__c..d", "a-b-c-d"),
        ("pypi", "x", "x"),
    ],
)
def test_valid_names_are_normalized(ecosystem: str, name: str, expected: str) -> None:
    assert normalize(ecosystem, name) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("ecosystem", "name"),
    [
        ("npm", ""),
        ("npm", "../../etc/passwd"),
        ("npm", "a/b"),
        ("npm", "@scope/a/b"),
        ("npm", "@/x"),
        ("npm", "React"),  # npm names are lowercase
        ("npm", "a b"),
        ("npm", "a?x=1"),
        ("npm", "a#frag"),
        ("npm", "evil.com:80@host"),
        ("npm", "a" * 215),
        ("npm", ".hidden"),
        ("npm", "_private"),
        ("pypi", ""),
        ("pypi", "../x"),
        ("pypi", "a/b"),
        ("pypi", "a b"),
        ("pypi", "-leading"),
        ("pypi", "trailing-"),
        ("pypi", "a?b"),
        ("pypi", "a" * 215),
        ("pypi", "name\n"),
    ],
)
def test_invalid_names_are_rejected(ecosystem: str, name: str) -> None:
    assert normalize(ecosystem, name) is None  # type: ignore[arg-type]


@respx.mock
async def test_an_invalid_name_never_makes_a_request() -> None:
    route = respx.route().respond(json={})
    registry = client()
    for name in ["../../x", "a/b", "http://evil.com", "a#b", ""]:
        assert await registry.latest_version("npm", name) is None
        assert await registry.latest_version("pypi", name) is None
    assert route.call_count == 0


# ---- lookups ---------------------------------------------------------------------------


@respx.mock
async def test_npm_latest() -> None:
    route = npm("react", "19.1.0")
    assert await client().latest_version("npm", "react") == "19.1.0"
    assert route.call_count == 1


@respx.mock
async def test_scoped_npm_packages_are_encoded_into_one_segment() -> None:
    route = respx.get(f"{NPM_URL}/@types%2Fnode/latest").respond(json={"version": "22.1.0"})
    assert await client().latest_version("npm", "@types/node") == "22.1.0"
    assert route.call_count == 1


@respx.mock
async def test_pypi_latest_uses_the_canonical_name() -> None:
    route = pypi("typing-extensions", "4.12.2")
    assert await client().latest_version("pypi", "Typing_Extensions") == "4.12.2"
    assert route.call_count == 1


@respx.mock
async def test_only_the_two_registry_hosts_are_ever_contacted() -> None:
    npm_route, pypi_route = npm("a"), pypi("a")
    registry = client()
    await registry.latest_version("npm", "a")
    await registry.latest_version("pypi", "a")
    assert npm_route.call_count == 1 and pypi_route.call_count == 1
    assert [c.request.url.host for c in respx.calls] == ["registry.npmjs.org", "pypi.org"]


@respx.mock
async def test_redirects_are_not_followed() -> None:
    respx.get(f"{NPM_URL}/a/latest").respond(302, headers={"location": "https://evil.example/x"})
    evil = respx.get("https://evil.example/x").respond(json={"version": "9.9.9"})
    async with registry_client() as registry:
        assert await registry.latest_version("npm", "a") is None
    assert evil.call_count == 0


@respx.mock
@pytest.mark.parametrize("status", [404, 403, 429, 500, 503])
async def test_error_statuses_mean_unknown(status: int) -> None:
    respx.get(f"{NPM_URL}/a/latest").respond(status)
    assert await client().latest_version("npm", "a") is None


@respx.mock
@pytest.mark.parametrize(
    "body",
    [
        "not json",
        "[]",
        "{}",
        '{"version": 5}',
        '{"version": ""}',
        '{"version": null}',
        '{"version": "' + "9" * 100 + '"}',
        '{"info": {"version": "1.0"}}',  # The PyPI shape on an npm URL
    ],
)
async def test_malformed_responses_mean_unknown(body: str) -> None:
    respx.get(f"{NPM_URL}/a/latest").respond(200, text=body)
    assert await client().latest_version("npm", "a") is None


@respx.mock
async def test_network_errors_mean_unknown() -> None:
    for error in (
        httpx.ConnectError("down"),
        httpx.ReadTimeout("slow"),
        httpx.RemoteProtocolError("x"),
    ):
        respx.get(f"{NPM_URL}/a/latest").mock(side_effect=error)
        assert await client().latest_version("npm", "a") is None


@respx.mock
async def test_oversized_responses_are_dropped() -> None:
    huge = json.dumps({"version": "1.0.0", "pad": "x" * (MAX_RESPONSE_BYTES + 10)})
    respx.get(f"{NPM_URL}/big/latest").respond(200, text=huge)
    assert await client().latest_version("npm", "big") is None


# ---- cache -----------------------------------------------------------------------------


@respx.mock
async def test_results_are_cached_and_the_second_lookup_makes_no_request() -> None:
    route, cache = npm("react", "19.1.0"), MemoryCache()
    registry = client(cache)
    assert await registry.latest_version("npm", "react") == "19.1.0"
    assert await registry.latest_version("npm", "react") == "19.1.0"
    assert route.call_count == 1 and cache.data == {"npm:react": "19.1.0"}


@respx.mock
async def test_the_cache_is_keyed_by_canonical_name_and_ecosystem() -> None:
    npm_route, pypi_route, cache = npm("flask", "1.0.0"), pypi("flask", "3.0.0"), MemoryCache()
    registry = client(cache)
    assert await registry.latest_version("npm", "flask") == "1.0.0"
    assert await registry.latest_version("pypi", "Flask") == "3.0.0"
    assert await registry.latest_version("pypi", "FLASK") == "3.0.0"
    assert npm_route.call_count == 1 and pypi_route.call_count == 1


@respx.mock
async def test_failures_are_not_cached() -> None:
    respx.get(f"{NPM_URL}/a/latest").respond(500)
    cache = MemoryCache()
    await client(cache).latest_version("npm", "a")
    assert cache.data == {}


@respx.mock
async def test_a_cache_hit_works_with_the_network_down() -> None:
    cache = MemoryCache()
    cache.data["npm:react"] = "19.0.0"
    respx.route().mock(side_effect=httpx.ConnectError("down"))
    assert await client(cache).latest_version("npm", "react") == "19.0.0"


async def test_redis_cache_round_trip_and_ttl(redis_client) -> None:  # type: ignore[no-untyped-def]
    cache = RedisVersionCache(redis_client, ttl_seconds=60)
    assert await cache.get("npm:zz-test") is None
    await cache.set("npm:zz-test", "2.0.0")
    assert await cache.get("npm:zz-test") == "2.0.0"
    assert 0 < await redis_client.ttl("registry:npm:zz-test") <= 60
    await redis_client.delete("registry:npm:zz-test")


async def test_a_broken_redis_never_raises() -> None:
    class Broken:
        async def get(self, key: str) -> object:
            raise ConnectionError("redis is down")

        set = get

    cache = RedisVersionCache(Broken())  # type: ignore[arg-type]
    assert await cache.get("k") is None
    await cache.set("k", "1.0.0")


# ---- many at once ----------------------------------------------------------------------


@respx.mock
async def test_lookup_many_returns_one_entry_per_distinct_package() -> None:
    npm("react", "19.0.0"), pypi("flask", "3.1.0")
    respx.get(f"{NPM_URL}/gone/latest").respond(404)
    result = await client().lookup_many(
        [("npm", "react"), ("pypi", "flask"), ("npm", "gone"), ("npm", "react")]
    )
    assert result == {("npm", "react"): "19.0.0", ("pypi", "flask"): "3.1.0", ("npm", "gone"): None}


@respx.mock
async def test_lookup_many_stops_at_the_time_budget() -> None:
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200, json={"version": "1.0.0"})

    respx.route().mock(side_effect=slow)
    started = asyncio.get_running_loop().time()
    result = await client().lookup_many([("npm", "a"), ("npm", "b")], budget_seconds=0.2)
    assert asyncio.get_running_loop().time() - started < 2
    assert result == {("npm", "a"): None, ("npm", "b"): None}


@respx.mock
async def test_lookup_many_limits_concurrency() -> None:
    active = peak = 0

    async def watch(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.02)
        active -= 1
        return httpx.Response(200, json={"version": "1.0.0"})

    respx.route().mock(side_effect=watch)
    await client().lookup_many([("npm", f"pkg-{i}") for i in range(40)])
    assert 1 < peak <= 8


@respx.mock
async def test_the_circuit_breaker_stops_asking_a_dead_registry() -> None:
    route = respx.route().mock(side_effect=httpx.ConnectError("down"))
    registry = client()
    for i in range(CIRCUIT_BREAKER_FAILURES + 10):
        assert await registry.latest_version("npm", f"pkg-{i}") is None
    assert route.call_count == CIRCUIT_BREAKER_FAILURES


@respx.mock
async def test_a_success_resets_the_breaker() -> None:
    respx.get(f"{NPM_URL}/bad/latest").mock(side_effect=httpx.ConnectError("down"))
    npm("good", "1.0.0")
    registry = client()
    for _ in range(CIRCUIT_BREAKER_FAILURES - 1):
        await registry.latest_version("npm", "bad")
    assert await registry.latest_version("npm", "good") == "1.0.0"
    for _ in range(CIRCUIT_BREAKER_FAILURES - 1):
        await registry.latest_version("npm", "bad")
    assert await registry.latest_version("npm", "good") == "1.0.0"  # Still reachable
