"""The timing script's own logic, run against a tiny in-process app. No server, no database."""

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from scripts import read_timing
from scripts.read_timing import (
    RateLimited,
    Target,
    largest_file,
    local_only,
    measure,
    passed,
    percentile,
    render,
    summarize,
    targets_for,
)


def test_percentile_is_the_nearest_rank() -> None:
    values = [float(n) for n in range(1, 101)]
    assert percentile(values, 0.50) == 50.0
    assert percentile(values, 0.95) == 95.0
    assert percentile(values, 0.99) == 99.0
    assert percentile(values, 1.0) == 100.0
    assert percentile([7.0], 0.95) == 7.0
    assert percentile([], 0.95) == 0.0
    assert percentile([3.0, 1.0, 2.0], 0.5) == 2.0  # Unsorted input


def test_a_single_slow_request_moves_the_p99_and_max_but_not_the_median() -> None:
    timings = [10.0] * 99 + [900.0]
    result = summarize("x", timings, [200] * 100, elapsed=1.0, size=10)
    assert (result.p50_ms, result.p95_ms, result.p99_ms, result.max_ms) == (10.0, 10.0, 10.0, 900.0)
    assert result.requests_per_second == 100.0


def test_non_2xx_statuses_are_errors_and_counted_by_code() -> None:
    result = summarize("x", [1.0] * 4, [200, 404, 500, 0], elapsed=1.0, size=0)
    assert (result.ok, result.errors) == (1, 3)
    assert result.statuses == {"200": 1, "404": 1, "500": 1, "0": 1}


def test_the_largest_file_is_found_in_the_tree() -> None:
    tree = {
        "kind": "dir",
        "path": "",
        "children": [
            {"kind": "file", "path": "a.py", "loc": 5},
            {
                "kind": "dir",
                "path": "src",
                "children": [{"kind": "file", "path": "src/big.py", "loc": 900}],
            },
        ],
    }
    assert largest_file(tree) == ("src/big.py", 900)


def test_the_file_path_is_url_encoded_in_the_target() -> None:
    target = next(t for t in targets_for(3, "a b/c&d.py") if "files" in t.path)
    assert target.path == "/api/v1/repos/3/files?path=a%20b/c%26d.py"


def test_the_budget_decides_pass_or_fail() -> None:
    fast = summarize("a", [5.0] * 10, [200] * 10, 1.0, 0)
    slow = summarize("b", [900.0] * 10, [200] * 10, 1.0, 0)
    broken = summarize("c", [1.0] * 10, [200] * 9 + [500], 1.0, 0)
    assert passed([fast], 500)
    assert not passed([fast, slow], 500)
    assert not passed([broken], 500)
    assert "OVER BUDGET" in render([fast, slow], 500).splitlines()[2]
    assert "OVER BUDGET" not in render([fast], 500)


def test_only_this_machine_is_a_target_unless_allowed() -> None:
    local_only("http://127.0.0.1:8000", False)
    local_only("http://localhost:8000", False)
    local_only("http://[::1]:8000", False)
    for remote in ("https://api.example.com", "http://10.0.0.5:8000", "http://localhost.evil.com"):
        with pytest.raises(SystemExit):
            local_only(remote, False)
    local_only("https://api.example.com", True)


def test_the_arguments_are_checked() -> None:
    with pytest.raises(SystemExit):
        read_timing.parse(["--repo-id", "1", "--github-id", "1", "--requests", "0"])
    args = read_timing.parse(["--repo-id", "1", "--github-id", "2"])
    assert (args.requests, args.concurrency, args.budget_p95_ms) == (200, 10, 500.0)


def tiny_app() -> FastAPI:
    app = FastAPI()

    @app.get("/ok")
    async def ok() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/limited")
    async def limited() -> JSONResponse:
        return JSONResponse({"error": "slow down"}, status_code=429)

    return app


async def test_measure_counts_every_request_and_respects_the_concurrency() -> None:
    transport = httpx.ASGITransport(app=tiny_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        result = await measure(client, Target("ok", "/ok"), requests=25, concurrency=5)
    assert (result.requests, result.ok, result.errors) == (25, 25, 0)
    assert result.p95_ms >= result.p50_ms > 0
    assert result.bytes > 0


async def test_a_429_stops_the_run_instead_of_timing_the_limiter() -> None:
    transport = httpx.ASGITransport(app=tiny_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        with pytest.raises(RateLimited):
            await measure(client, Target("limited", "/limited"), requests=3, concurrency=1)


async def test_a_refused_connection_is_a_failed_request_not_a_crash() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(refuse), base_url="http://test"
    ) as client:
        result = await measure(client, Target("down", "/x"), requests=4, concurrency=2)
    assert (result.ok, result.errors, result.statuses) == (0, 4, {"0": 4})


async def test_the_owner_only_endpoint_is_skipped_for_a_user_without_the_repo(
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = FastAPI()

    @app.get("/api/v1/repos/{repo_id}/tree")
    async def tree(repo_id: int) -> dict[str, object]:
        return {"root": {"kind": "file", "path": "a.py", "loc": 1}}

    @app.get("/api/v1/repos/{repo_id}/chat/sessions")
    async def sessions(repo_id: int) -> JSONResponse:
        return JSONResponse({"error": "not found"}, status_code=404)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Every other endpoint is a 404 here, which is fine: only the skip is under test.
        results = await read_timing.run(client, 1, requests=1, concurrency=1, warmup=0)
    names = [result.name for result in results]
    assert "GET /repos/{id}/chat/sessions" not in names
    assert "GET /repos/{id}/tree" in names
    assert "skipped GET /repos/{id}/chat/sessions" in capsys.readouterr().out


def test_an_endpoint_with_its_own_budget_is_held_to_that_one() -> None:
    graph = summarize("graph", [800.0] * 10, [200] * 10, 1.0, 0)
    graph.budget_ms = 1000.0
    other = summarize("tree", [800.0] * 10, [200] * 10, 1.0, 0)
    assert passed([graph], 500)  # Over the general 500 ms, inside its own 1 s
    assert not passed([other], 500)
    assert "OVER BUDGET" not in render([graph], 500)
    assert "(limit 1000 ms)" in render([graph], 500)
    graph.p95_ms = 1200.0
    assert not passed([graph], 500) and "OVER BUDGET" in render([graph], 500)


def test_the_graph_target_carries_the_one_second_budget() -> None:
    budgets = {t.name: t.budget_ms for t in targets_for(1, "a.py")}
    assert budgets["GET /repos/{id}/graph"] == read_timing.GRAPH_BUDGET_MS == 1000.0
    assert sum(1 for value in budgets.values() if value is not None) == 1
