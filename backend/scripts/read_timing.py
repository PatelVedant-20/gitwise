"""Timing sanity check of the main read endpoints against a running API.

Local use only: it is not run by pytest or CI, it sends GET requests only, and it refuses to
talk to anything but this machine unless you say `--allow-remote`. It replaces the roadmap's
k6 step for the read side (see docs/testing.md).

    # Terminal 1: an API with the read limit out of the way (it is 120 a minute per user)
    $env:READ_RATE_LIMIT = "100000"; make api
    # Terminal 2: a repository that is indexed and that this user may read
    cd backend; uv run python -m scripts.read_timing --repo-id 9 --github-id 195135759

It signs a session token with AUTH_SECRET from the environment or .env, the way the web app
does, and never prints it. Exit code 1 if any endpoint's p95 is over --budget-p95-ms or any
request failed, so it can gate a local check.
"""

import argparse
import asyncio
import json
import math
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import quote, urlparse

import httpx

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}
# The folder graph is rebuilt from the stored edges on every request (nothing is cached), and it
# is the heaviest read: on the largest repository measured it took about 23 ms alone but p95
# 570 to 600 ms with 10 requests in parallel on one process. 1 s is the limit this check holds it
# to. Caching it per repository and commit would remove most of that and is on the later list.
GRAPH_BUDGET_MS = 1000.0


@dataclass
class Target:
    name: str
    path: str
    # Only the user's own repositories have chat sessions: for anyone else it is a 404, which
    # is the right answer and not something to time.
    needs_ownership: bool = False
    # A p95 limit for this endpoint alone, when the general one does not fit it.
    budget_ms: float | None = None


@dataclass
class Result:
    name: str
    requests: int
    ok: int
    errors: int
    statuses: dict[str, int]
    p50_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float
    mean_ms: float
    requests_per_second: float
    bytes: int = 0
    budget_ms: float | None = None  # This endpoint's own limit, if it has one
    failures: list[str] = field(default_factory=list)


class RateLimited(Exception):
    """The server answered 429: the numbers would measure the limiter, not the endpoint."""


def percentile(values: list[float], fraction: float) -> float:
    """Nearest-rank percentile: the smallest value that at least `fraction` of values do not
    exceed. 0 for an empty list."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(math.ceil(fraction * len(ordered)), 1)
    return ordered[min(rank, len(ordered)) - 1]


def summarize(
    name: str, timings_ms: list[float], statuses: list[int], elapsed: float, size: int
) -> Result:
    counts: dict[str, int] = {}
    for status in statuses:
        counts[str(status)] = counts.get(str(status), 0) + 1
    ok = sum(1 for status in statuses if 200 <= status < 300)
    return Result(
        name=name,
        requests=len(statuses),
        ok=ok,
        errors=len(statuses) - ok,
        statuses=counts,
        p50_ms=round(percentile(timings_ms, 0.50), 1),
        p95_ms=round(percentile(timings_ms, 0.95), 1),
        p99_ms=round(percentile(timings_ms, 0.99), 1),
        max_ms=round(max(timings_ms, default=0.0), 1),
        mean_ms=round(statistics.fmean(timings_ms), 1) if timings_ms else 0.0,
        requests_per_second=round(len(statuses) / elapsed, 1) if elapsed > 0 else 0.0,
        bytes=size,
    )


def largest_file(node: dict[str, Any]) -> tuple[str, int]:
    """The path and line count of the biggest file under a tree node."""
    if node.get("kind") == "file":
        return str(node["path"]), int(node.get("loc", 0))
    best = ("", -1)
    for child in node.get("children", []):
        candidate = largest_file(child)
        if candidate[1] > best[1]:
            best = candidate
    return best


def targets_for(repo_id: int, file_path: str) -> list[Target]:
    base = f"/api/v1/repos/{repo_id}"
    return [
        Target("GET /health", "/api/v1/health"),
        Target("GET /me", "/api/v1/me"),
        Target("GET /repos", "/api/v1/repos?limit=20"),
        Target("GET /repos/{id}", base),
        Target("GET /repos/{id}/tree", f"{base}/tree"),
        Target("GET /repos/{id}/files (largest file)", f"{base}/files?path={quote(file_path)}"),
        Target("GET /repos/{id}/graph", f"{base}/graph", budget_ms=GRAPH_BUDGET_MS),
        Target("GET /repos/{id}/architecture", f"{base}/architecture"),
        Target("GET /repos/{id}/summary", f"{base}/summary"),
        Target("GET /repos/{id}/analysis", f"{base}/analysis"),
        Target("GET /repos/{id}/chat/sessions", f"{base}/chat/sessions", needs_ownership=True),
    ]


async def measure(
    client: httpx.AsyncClient, target: Target, requests: int, concurrency: int
) -> Result:
    timings: list[float] = []
    statuses: list[int] = []
    sizes: list[int] = []
    gate = asyncio.Semaphore(concurrency)

    async def one() -> None:
        async with gate:
            started = time.perf_counter()
            try:
                response = await client.get(target.path)
                status, size = response.status_code, len(response.content)
            except httpx.HTTPError:
                status, size = 0, 0
            timings.append((time.perf_counter() - started) * 1000)
            statuses.append(status)
            sizes.append(size)
        if status == 429:
            raise RateLimited(target.name)

    started = time.perf_counter()
    await asyncio.gather(*[one() for _ in range(requests)])
    elapsed = time.perf_counter() - started
    result = summarize(target.name, timings, statuses, elapsed, max(sizes, default=0))
    result.budget_ms = target.budget_ms
    return result


async def run(
    client: httpx.AsyncClient,
    repo_id: int,
    *,
    requests: int,
    concurrency: int,
    warmup: int,
) -> list[Result]:
    tree = await client.get(f"/api/v1/repos/{repo_id}/tree")
    if tree.status_code != 200:
        raise SystemExit(
            f"Could not read repository {repo_id}: HTTP {tree.status_code}. Is it indexed, and "
            "may this user read it?"
        )
    file_path, _ = largest_file(tree.json()["root"])
    targets = targets_for(repo_id, file_path)
    results = []
    for target in targets:
        if target.needs_ownership and (await client.get(target.path)).status_code == 404:
            print(f"skipped {target.name}: the repository is not in this user's list")
            continue
        if warmup:
            await measure(client, target, warmup, 1)  # Caches, connections, query plans
        results.append(await measure(client, target, requests, concurrency))
    return results


def limit_for(result: Result, default_ms: float) -> float:
    return result.budget_ms if result.budget_ms is not None else default_ms


def render(results: list[Result], budget_ms: float) -> str:
    width = max(len(result.name) for result in results)
    lines = [
        f"{'endpoint'.ljust(width)}  {'n':>5} {'err':>4} {'p50':>8} {'p95':>8} {'p99':>8} "
        f"{'max':>8} {'req/s':>7} {'size':>9}"
    ]
    for result in results:
        limit = limit_for(result, budget_ms)
        flag = "  OVER BUDGET" if result.p95_ms > limit else ""
        note = f"  (limit {limit:g} ms)" if result.budget_ms is not None and not flag else ""
        flag = flag or note
        lines.append(
            f"{result.name.ljust(width)}  {result.requests:>5} {result.errors:>4} "
            f"{result.p50_ms:>6.1f}ms {result.p95_ms:>6.1f}ms {result.p99_ms:>6.1f}ms "
            f"{result.max_ms:>6.1f}ms {result.requests_per_second:>7.1f} "
            f"{result.bytes / 1024:>7.1f}KB{flag}"
        )
    lines.append(f"p95 budget: {budget_ms:g} ms (an endpoint with its own limit says so)")
    return "\n".join(lines)


def passed(results: list[Result], budget_ms: float) -> bool:
    return all(
        result.errors == 0 and result.p95_ms <= limit_for(result, budget_ms) for result in results
    )


def local_only(base_url: str, allow_remote: bool) -> None:
    host = urlparse(base_url).hostname or ""
    if host not in LOCAL_HOSTS and not allow_remote:
        raise SystemExit(
            f"Refusing to send load to {host}. This script is for a server on this machine; "
            "pass --allow-remote only for a server you own."
        )


def session_token(github_id: int, login: str) -> str:
    import jwt

    from app.core.config import get_settings

    secret = get_settings().auth_secret.get_secret_value()
    if not secret:
        raise SystemExit("AUTH_SECRET is not set (environment or .env), so no token can be made.")
    now = int(time.time())
    claims = {"sub": str(github_id), "login": login, "iat": now, "exp": now + 3600}
    return jwt.encode(claims, secret, algorithm="HS256")


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else "")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--repo-id", type=int, required=True)
    parser.add_argument(
        "--github-id", type=int, required=True, help="A user who may read the repo."
    )
    parser.add_argument("--login", default="timing-check")
    parser.add_argument("--requests", type=int, default=200, help="Per endpoint.")
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--warmup", type=int, default=10)
    parser.add_argument("--budget-p95-ms", type=float, default=500.0)
    parser.add_argument("--json", dest="json_path", help="Also write the results to this file.")
    parser.add_argument("--allow-remote", action="store_true")
    args = parser.parse_args(argv)
    if args.requests < 1 or args.concurrency < 1 or args.warmup < 0:
        parser.error("--requests and --concurrency must be at least 1, --warmup at least 0.")
    return args


async def main(argv: list[str] | None = None) -> int:
    args = parse(argv)
    local_only(args.base_url, args.allow_remote)
    headers = {"Authorization": f"Bearer {session_token(args.github_id, args.login)}"}
    limits = httpx.Limits(max_connections=args.concurrency)
    async with httpx.AsyncClient(
        base_url=args.base_url, headers=headers, timeout=30, limits=limits
    ) as client:
        try:
            results = await run(
                client,
                args.repo_id,
                requests=args.requests,
                concurrency=args.concurrency,
                warmup=args.warmup,
            )
        except RateLimited as error:
            print(
                f"{error} answered 429. Start the API with READ_RATE_LIMIT=100000 so the limiter "
                "is not what gets measured.",
                file=sys.stderr,
            )
            return 2
        except httpx.ConnectError:
            print(f"Nothing is listening at {args.base_url}. Start the API first.", file=sys.stderr)
            return 2
    print(render(results, args.budget_p95_ms))
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as handle:
            json.dump([asdict(result) for result in results], handle, indent=2)
    return 0 if passed(results, args.budget_p95_ms) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
