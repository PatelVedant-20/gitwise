"""The chat timing script's own logic. It never starts the real app or touches a model."""

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse

from scripts import chat_timing
from scripts.chat_timing import check_scratch, drive, one_stream, passed, render, summarize


def test_only_a_scratch_database_and_a_non_default_redis_are_allowed() -> None:
    check_scratch("postgresql+asyncpg://u:p@localhost:5433/gitwise_timing", "redis://localhost/14")
    check_scratch("postgresql+asyncpg://u:p@localhost:5433/gitwise_test", "redis://localhost/15")
    for database in ("gitwise", "postgres", "gitwise_timing_old", "timing"):
        with pytest.raises(SystemExit):
            check_scratch(f"postgresql+asyncpg://u:p@localhost:5433/{database}", "redis://h/14")
    for redis in ("redis://localhost:6379/0", "redis://localhost:6379", "redis://localhost/"):
        with pytest.raises(SystemExit):
            check_scratch("postgresql+asyncpg://u:p@localhost/gitwise_timing", redis)


def test_the_summary_and_the_budget() -> None:
    fast = summarize([100.0] * 20, [300.0] * 20, 0, [], 20, False)
    assert (fast.first_token_p95_ms, fast.total_p95_ms, fast.streams) == (100.0, 300.0, 20)
    assert passed(fast, 2000) and "OVER BUDGET" not in render(fast, 2000)
    slow = summarize([2500.0] * 20, [3000.0] * 20, 0, [], 20, True)
    assert not passed(slow, 2000) and "OVER BUDGET" in render(slow, 2000)
    broken = summarize([10.0] * 19, [20.0] * 19, 1, ["HTTP 500"], 20, False)
    assert broken.streams == 20 and not passed(broken, 2000)
    assert "error: HTTP 500" in render(broken, 2000)


def sse_app(events: list[str], status: int = 200) -> FastAPI:
    app = FastAPI()

    @app.post("/api/v1/repos/{repo_id}/chat")
    async def chat(repo_id: int) -> StreamingResponse:
        async def body() -> object:
            for event in events:
                yield event

        return StreamingResponse(body(), media_type="text/event-stream", status_code=status)  # type: ignore[arg-type]

    return app


GOOD = [
    ": heartbeat\n\n",
    'event: token\ndata: {"text":"Hi "}\n\n',
    'event: token\ndata: {"text":"there"}\n\n',
    'event: citations\ndata: {"citations":[]}\n\n',
    'event: done\ndata: {"content":"Hi there"}\n\n',
]


async def run_against(app: FastAPI, **options: int) -> object:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await drive(client, 1, rerank=False, **options)  # type: ignore[arg-type]


async def test_a_good_stream_gives_a_first_token_time_before_the_total() -> None:
    transport = httpx.ASGITransport(app=sse_app(GOOD))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        first, total = await one_stream(client, 1, "q")
    assert 0 <= first <= total


async def test_every_stream_is_counted_and_none_fail_on_a_good_server() -> None:
    result = await run_against(sse_app(GOOD), streams=30, concurrency=6)
    assert isinstance(result, chat_timing.ChatResult)
    assert (result.streams, result.failed, result.concurrency) == (30, 0, 6)


@pytest.mark.parametrize(
    "events",
    [
        [],  # Nothing at all
        [": heartbeat\n\n"],  # Only a heartbeat
        ['event: token\ndata: {"text":"x"}\n\n'],  # Never finishes
        ['event: error\ndata: {"code":"llm_unavailable"}\n\n'],
        ['event: done\ndata: {"content":""}\n\n'],  # No token before done
    ],
)
async def test_a_stream_that_does_not_deliver_a_token_and_finish_is_a_failure(
    events: list[str],
) -> None:
    result = await run_against(sse_app(events), streams=4, concurrency=2)
    assert isinstance(result, chat_timing.ChatResult)
    assert result.failed == 4 and result.errors


async def test_an_http_error_is_a_failure_with_its_status() -> None:
    result = await run_against(sse_app(GOOD, status=500), streams=2, concurrency=1)
    assert isinstance(result, chat_timing.ChatResult)
    assert result.failed == 2 and "HTTP 500" in result.errors[0]


def test_the_arguments_are_checked() -> None:
    with pytest.raises(SystemExit):
        chat_timing.parse(["--repo-id", "1", "--github-id", "1", "--streams", "0"])
    args = chat_timing.parse(["--repo-id", "1", "--github-id", "2"])
    assert (args.streams, args.concurrency, args.budget_p95_ms, args.rerank) == (
        100,
        20,
        2000.0,
        False,
    )


def test_a_run_that_asked_for_the_reranker_must_have_used_it() -> None:
    used = summarize([100.0] * 10, [200.0] * 10, 0, [], 20, True)
    used.prompts, used.reranked_prompts = 10, 10
    skipped = summarize([100.0] * 10, [200.0] * 10, 0, [], 20, True)
    skipped.prompts, skipped.reranked_prompts = 10, 4
    assert passed(used, 2000)
    assert not passed(skipped, 2000)  # Fast, but not measuring what it says it measures
    assert "prompts built with the reranker: 4 of 10" in render(skipped, 2000)


def test_the_prompt_counter_counts_only_the_chat_prompt_records() -> None:
    import logging

    counter = chat_timing.PromptCounter()

    def record(message: str, **extra: object) -> logging.LogRecord:
        made = logging.LogRecord("app.chat", logging.INFO, "f", 1, message, None, None)
        made.__dict__.update(extra)
        return made

    counter.emit(record("chat prompt built", reranked=True))
    counter.emit(record("chat prompt built", reranked=False))
    counter.emit(record("citations checked"))
    assert (counter.prompts, counter.reranked) == (2, 1)
