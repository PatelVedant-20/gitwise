"""Time to the first chat token, with a fake model, over real HTTP and a real database.

Local use only, never in CI. It starts the real API in this process with the language model and
the embedding provider replaced by fakes (nothing is sent to Gemini or Groq), then opens many
chat streams at once and measures how long the first `token` event takes to arrive. That time is
our own work: loading the repository, embedding the question (fake), vector and full-text
search, fusing and optionally reranking the results, and building the prompt. It does not
include a real model's own delay. The roadmap's target is a p95 under 2 seconds with 20 streams.

Chat saves every question and answer, so this refuses to run against anything but a scratch
copy of the database (a name ending in `_timing` or `_test`) and a Redis database other than 0:

    docker exec gitwise-db-1 psql -U gitwise -d postgres `
        -c "CREATE DATABASE gitwise_timing TEMPLATE gitwise"
    $env:DATABASE_URL = "postgresql+asyncpg://gitwise:gitwise@localhost:5433/gitwise_timing"
    $env:REDIS_URL = "redis://localhost:6379/14"
    cd backend; uv run python -m scripts.chat_timing --repo-id 9 --github-id 195135759

The reranker is off unless you pass --rerank (it needs `uv sync --extra rerank`), because CI
runs without it. Exit code 1 if any stream failed or the p95 is over --budget-p95-ms.
"""

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from scripts.read_timing import percentile

RERANK_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"  # The model ADR-0013 chose
QUESTIONS = [
    "How is the password checked?",
    "Where does the application start?",
    "What does the main module do?",
    "How are errors handled?",
    "Which files deal with configuration?",
    "How is the database accessed?",
    "What happens when a request comes in?",
    "Where are the tests for this code?",
    "How does authentication work?",
    "What are the main entry points?",
    "Which functions are the most complex?",
    "How are dependencies declared?",
]
ANSWER = (
    "The code does this in a few steps. First it reads the input and checks it. "
    "Then it looks the value up and compares it with what is stored. "
    "Last it returns the result to the caller, or raises an error if nothing matched. "
    "That is the whole path, as far as the shown excerpts go."
)


@dataclass
class ChatResult:
    streams: int
    failed: int
    first_token_p50_ms: float
    first_token_p95_ms: float
    first_token_p99_ms: float
    first_token_max_ms: float
    total_p95_ms: float
    concurrency: int
    rerank: bool
    errors: list[str]
    reranked_prompts: int = 0
    prompts: int = 0


def check_scratch(database_url: str, redis_url: str) -> None:
    """Refuse to write chat history into a real database or Redis."""
    database = urlparse(database_url.replace("+asyncpg", "")).path.lstrip("/")
    if not database.endswith(("_timing", "_test")):
        raise SystemExit(
            f"Refusing to run against database '{database}': chat saves every question. Use a "
            "copy whose name ends in _timing (see the top of this file)."
        )
    redis_db = urlparse(redis_url).path.lstrip("/") or "0"
    if redis_db == "0":
        raise SystemExit("Refusing to use Redis database 0. Set REDIS_URL to .../14 for this.")


def summarize(
    first: list[float],
    total: list[float],
    failed: int,
    errors: list[str],
    concurrency: int,
    rerank: bool,
) -> ChatResult:
    return ChatResult(
        streams=len(first) + failed,
        failed=failed,
        first_token_p50_ms=round(percentile(first, 0.50), 1),
        first_token_p95_ms=round(percentile(first, 0.95), 1),
        first_token_p99_ms=round(percentile(first, 0.99), 1),
        first_token_max_ms=round(max(first, default=0.0), 1),
        total_p95_ms=round(percentile(total, 0.95), 1),
        concurrency=concurrency,
        rerank=rerank,
        errors=errors[:5],
    )


async def one_stream(client: httpx.AsyncClient, repo_id: int, question: str) -> tuple[float, float]:
    """(ms to the first token event, ms to the end of the stream). Raises if it did not finish."""
    started = time.perf_counter()
    first: float | None = None
    done = False
    async with client.stream(
        "POST", f"/api/v1/repos/{repo_id}/chat", json={"message": question}
    ) as response:
        if response.status_code != 200:
            await response.aread()
            raise RuntimeError(f"HTTP {response.status_code}: {response.text[:120]}")
        event = ""
        async for line in response.aiter_lines():
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
                if event == "token" and first is None:
                    first = (time.perf_counter() - started) * 1000
                elif event == "done":
                    done = True
                elif event == "error":
                    raise RuntimeError("the stream ended with an error event")
    if first is None or not done:
        raise RuntimeError("the stream ended without a token or without done")
    return first, (time.perf_counter() - started) * 1000


async def drive(
    client: httpx.AsyncClient, repo_id: int, *, streams: int, concurrency: int, rerank: bool
) -> ChatResult:
    first: list[float] = []
    total: list[float] = []
    errors: list[str] = []
    failed = 0
    COUNTER.prompts = COUNTER.reranked = 0
    gate = asyncio.Semaphore(concurrency)

    async def run(index: int) -> None:
        nonlocal failed
        async with gate:
            try:
                a, b = await one_stream(client, repo_id, QUESTIONS[index % len(QUESTIONS)])
            except (RuntimeError, httpx.HTTPError) as error:
                failed += 1
                errors.append(str(error) or type(error).__name__)
                return
            first.append(a)
            total.append(b)

    await asyncio.gather(*[run(i) for i in range(streams)])
    result = summarize(first, total, failed, errors, concurrency, rerank)
    result.prompts, result.reranked_prompts = COUNTER.prompts, COUNTER.reranked
    return result


def render(result: ChatResult, budget_ms: float) -> str:
    over = "  OVER BUDGET" if result.first_token_p95_ms > budget_ms else ""
    lines = [
        f"chat streams: {result.streams} ({result.failed} failed), {result.concurrency} at once, "
        f"reranker {'on' if result.rerank else 'off'}, fake model and embeddings",
        f"first token  p50 {result.first_token_p50_ms:.1f} ms   "
        f"p95 {result.first_token_p95_ms:.1f} ms   p99 {result.first_token_p99_ms:.1f} ms   "
        f"max {result.first_token_max_ms:.1f} ms{over}",
        f"whole answer p95 {result.total_p95_ms:.1f} ms",
        f"prompts built with the reranker: {result.reranked_prompts} of {result.prompts}",
        f"p95 budget: {budget_ms:g} ms",
    ]
    lines.extend(f"error: {message}" for message in result.errors)
    return "\n".join(lines)


def passed(result: ChatResult, budget_ms: float) -> bool:
    if result.rerank and result.reranked_prompts < result.prompts:
        return False  # Asked to measure with the reranker, but some answers skipped it
    return result.failed == 0 and result.first_token_p95_ms <= budget_ms


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Time to first chat token with a fake model.")
    parser.add_argument("--repo-id", type=int, required=True)
    parser.add_argument("--github-id", type=int, required=True, help="The repo's owner.")
    parser.add_argument("--login", default="timing-check")
    parser.add_argument("--streams", type=int, default=100, help="Total streams to open.")
    parser.add_argument("--concurrency", type=int, default=20, help="Streams open at once.")
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--port", type=int, default=8002)
    parser.add_argument("--budget-p95-ms", type=float, default=2000.0)
    parser.add_argument("--llm-delay-ms", type=float, default=0.0, help="Delay per fake chunk.")
    parser.add_argument("--rerank", action="store_true", help="Turn the local reranker on.")
    parser.add_argument("--json", dest="json_path")
    args = parser.parse_args(argv)
    if args.streams < 1 or args.concurrency < 1 or args.warmup < 0:
        parser.error("--streams and --concurrency must be at least 1.")
    return args


class PromptCounter(logging.Handler):
    """Counts the prompts the chat built and how many of them used the reranker."""

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.prompts = 0
        self.reranked = 0

    def emit(self, record: logging.LogRecord) -> None:
        if record.getMessage() == "chat prompt built":
            self.prompts += 1
            self.reranked += 1 if getattr(record, "reranked", False) else 0


COUNTER = PromptCounter()


def quiet_logs() -> None:
    """Only errors reach the console (one JSON line per request would drown the result), but
    the chat's own "prompt built" records are still counted."""
    for handler in logging.getLogger().handlers:
        handler.setLevel(logging.ERROR)
    logging.getLogger("app.chat").addHandler(COUNTER)


def build_app(llm_delay_ms: float) -> Any:
    """The real app with the model and embedding provider replaced. Imported late so the
    environment set in main() applies to the settings the routes read when they load."""
    from app.api.deps import get_embedder, get_llm
    from app.core.config import get_settings
    from app.main import create_app
    from app.services.llm import LLMClient
    from tests.fake_embeddings import FakeEmbeddingProvider
    from tests.fake_llm import FakeCompleter, chunk

    settings = get_settings().model_copy(update={"llm_model": "fake/primary", "llm_fallback": ""})
    words = ANSWER.split(" ")
    pieces = [chunk(word + " ") for word in words] + [chunk(None, usage=(900, len(words)))]

    class SlowCompleter(FakeCompleter):
        async def __call__(self, **kwargs: Any) -> Any:
            if llm_delay_ms:
                await asyncio.sleep(llm_delay_ms / 1000)
            return await super().__call__(**kwargs)

    completer = SlowCompleter({"fake/primary": pieces})
    embedder = FakeEmbeddingProvider()
    app = create_app()
    quiet_logs()
    app.dependency_overrides[get_llm] = lambda: LLMClient(settings=settings, completer=completer)
    app.dependency_overrides[get_embedder] = lambda: embedder
    return app


def session_token(github_id: int, login: str) -> str:
    import jwt

    from app.core.config import get_settings

    secret = get_settings().auth_secret.get_secret_value()
    if not secret:
        raise SystemExit("AUTH_SECRET is not set (environment or .env), so no token can be made.")
    now = int(time.time())
    claims = {"sub": str(github_id), "login": login, "iat": now, "exp": now + 3600}
    return jwt.encode(claims, secret, algorithm="HS256")


async def main(argv: list[str] | None = None) -> int:
    args = parse(argv)
    # Set before the app is imported: the routes read these when they are loaded.
    os.environ["CHAT_RATE_LIMIT"] = "1000000"
    os.environ["RERANK_ENABLED"] = "true" if args.rerank else "false"
    if args.rerank:
        os.environ.setdefault("RERANK_MODEL", RERANK_MODEL)

    from app.core.config import get_settings

    settings = get_settings()
    check_scratch(settings.database_url, settings.redis_url)

    import uvicorn

    server = uvicorn.Server(
        uvicorn.Config(
            build_app(args.llm_delay_ms), host="127.0.0.1", port=args.port, log_level="warning"
        )
    )
    serving = asyncio.create_task(server.serve())
    headers = {"Authorization": f"Bearer {session_token(args.github_id, args.login)}"}
    try:
        while not server.started:
            if serving.done():
                serving.result()
            await asyncio.sleep(0.05)
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{args.port}",
            headers=headers,
            timeout=60,
            limits=httpx.Limits(max_connections=args.concurrency),
        ) as client:
            if args.rerank:
                from app.services.rerank import warm_up

                print("loading the reranker...")
                if not await warm_up(settings):
                    print("The reranker did not load. Run `uv sync --extra rerank`.")
                    return 2
            if args.warmup:
                await drive(
                    client, args.repo_id, streams=args.warmup, concurrency=1, rerank=args.rerank
                )
            result = await drive(
                client,
                args.repo_id,
                streams=args.streams,
                concurrency=args.concurrency,
                rerank=args.rerank,
            )
    finally:
        server.should_exit = True
        await serving
    print(render(result, args.budget_p95_ms))
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as handle:
            json.dump(asdict(result), handle, indent=2)
    return 0 if passed(result, args.budget_p95_ms) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
