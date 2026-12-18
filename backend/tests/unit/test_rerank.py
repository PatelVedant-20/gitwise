"""services/rerank.py with a fake scorer: ordering, the token budget, fallbacks and loading."""

import asyncio
import logging
import sys
import threading
import time
from typing import Any

import pytest

from app.core.config import Settings
from app.services import rerank as rerank_module
from app.services.rerank import (
    HEADER_TOKENS,
    RankedChunk,
    _Loader,
    load_scorer,
    rerank,
    select_within_budget,
    warm_up,
)
from app.services.retrieval import ChunkHit, FusedHit


def fused_hit(i: int, content: str | None = None, symbol: str | None = None) -> FusedHit:
    hit = ChunkHit(
        chunk_id=i,
        path=f"app/file{i}.py",
        start_line=i,
        end_line=i + 5,
        symbol=symbol,
        content=content if content is not None else f"content {i}",
    )
    return FusedHit(hit, score=1 / (60 + i), vector_rank=i, text_rank=None)


def settings(**overrides: Any) -> Settings:
    return Settings(**{"rerank_top_n": 10, "rerank_candidates": 30, **overrides})  # type: ignore[arg-type]


def scorer_from(scores: dict[int, float]) -> Any:
    """A scorer that looks each passage up by the chunk number in its "File: app/fileN.py"."""

    def score(query: str, passages: list[str]) -> list[float]:
        return [scores[int(p.split("app/file")[1].split(".py")[0])] for p in passages]

    return score


def ids(result: Any) -> list[int]:
    return [c.hit.hit.chunk_id for c in result.chunks]


# ---- ordering ---------------------------------------------------------------------------------


async def test_chunks_are_ordered_by_the_model_not_by_search() -> None:
    fused = [fused_hit(i) for i in range(1, 6)]
    result = await rerank(
        "q", fused, settings(), scorer_from({1: 0.1, 2: 0.9, 3: 0.5, 4: 2.0, 5: -1})
    )
    assert ids(result) == [4, 2, 3, 1, 5]
    assert result.reranked is True
    assert [c.rerank_score for c in result.chunks] == [2.0, 0.9, 0.5, 0.1, -1]


async def test_equal_scores_keep_the_search_order() -> None:
    fused = [fused_hit(i) for i in range(1, 6)]
    result = await rerank("q", fused, settings(), scorer_from({1: 1, 2: 1, 3: 5, 4: 1, 5: 1}))
    assert ids(result) == [3, 1, 2, 4, 5]


async def test_only_the_top_n_are_kept() -> None:
    fused = [fused_hit(i) for i in range(1, 21)]
    result = await rerank(
        "q", fused, settings(rerank_top_n=8), scorer_from({i: float(i) for i in range(1, 21)})
    )
    assert ids(result) == list(range(20, 12, -1))


async def test_the_scorer_gets_the_question_and_each_chunk_with_its_location() -> None:
    seen: list[tuple[str, list[str]]] = []

    def score(query: str, passages: list[str]) -> list[float]:
        seen.append((query, passages))
        return [0.0] * len(passages)

    fused = [fused_hit(1, "def a(): ...", symbol="a"), fused_hit(2, "x = 1")]
    await rerank("what does a do?", fused, settings(), score)
    assert seen == [
        (
            "what does a do?",
            ["File: app/file1.py\nSymbol: a\n\ndef a(): ...", "File: app/file2.py\n\nx = 1"],
        )
    ]


async def test_only_the_best_candidates_are_scored() -> None:
    seen: list[int] = []

    def score(query: str, passages: list[str]) -> list[float]:
        seen.append(len(passages))
        return [0.0] * len(passages)

    await rerank("q", [fused_hit(i) for i in range(1, 31)], settings(rerank_candidates=12), score)
    assert seen == [12]
    # Never fewer than the number to keep, whatever the cap says.
    await rerank("q", [fused_hit(i) for i in range(1, 31)], settings(rerank_candidates=3), score)
    assert seen == [12, 10]


async def test_nothing_in_nothing_out() -> None:
    result = await rerank("q", [], settings(), scorer_from({}))
    assert result.chunks == [] and result.reranked is False and result.tokens == 0


# ---- the token budget ---------------------------------------------------------------------------


def ranked(*sizes: int) -> list[RankedChunk]:
    return [RankedChunk(fused_hit(i, "x" * (n * 4)), None) for i, n in enumerate(sizes, start=1)]


def test_chunks_are_taken_in_order_until_the_budget_is_used() -> None:
    chosen, used = select_within_budget(ranked(100, 100, 100, 100), top_n=10, max_tokens=360)
    assert [c.hit.hit.chunk_id for c in chosen] == [1, 2, 3]  # 120 each with the header
    assert used == 3 * (100 + HEADER_TOKENS)


def test_a_chunk_too_big_for_what_is_left_is_skipped_for_a_smaller_one() -> None:
    chosen, _ = select_within_budget(ranked(100, 500, 100, 50), top_n=10, max_tokens=300)
    assert [c.hit.hit.chunk_id for c in chosen] == [1, 3]  # 4 would be 120 + 120 + 70 > 300


def test_the_best_chunk_is_kept_even_if_it_alone_is_over_budget() -> None:
    chosen, used = select_within_budget(ranked(5000, 10), top_n=10, max_tokens=1000)
    assert [c.hit.hit.chunk_id for c in chosen] == [1] and used == 5000 + HEADER_TOKENS


def test_top_n_and_empty_input() -> None:
    chosen, _ = select_within_budget(ranked(*[10] * 20), top_n=8, max_tokens=10_000)
    assert len(chosen) == 8
    assert select_within_budget([], 10, 1000) == ([], 0)


async def test_the_default_cap_keeps_a_prompt_under_twelve_thousand_tokens() -> None:
    big = [fused_hit(i, "y" * 6000) for i in range(1, 31)]  # 1500 tokens each: the chunk limit
    result = await rerank(
        "q", big, settings(rerank_max_tokens=12_000), scorer_from({i: i for i in range(1, 31)})
    )
    assert result.tokens <= 12_000 and 1 <= len(result.chunks) <= 10
    assert len(result.chunks) == 7  # 7 x 1520 = 10,640; an eighth would be 12,160


# ---- when the model is not there --------------------------------------------------------------


async def test_when_disabled_the_search_order_is_kept_and_nothing_is_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def explode(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("must not load a model when reranking is off")

    monkeypatch.setattr(rerank_module._loader, "load", explode)
    monkeypatch.setattr(rerank_module._loader, "load_in_background", explode)
    result = await rerank("q", [fused_hit(i) for i in range(1, 15)], settings(rerank_enabled=False))
    assert ids(result) == list(range(1, 11))
    assert result.reranked is False and all(c.rerank_score is None for c in result.chunks)


async def test_a_scorer_that_raises_falls_back_to_the_search_order(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def broken(query: str, passages: list[str]) -> list[float]:
        raise RuntimeError("model blew up")

    with caplog.at_level(logging.WARNING, logger="app.rerank"):
        result = await rerank("q", [fused_hit(i) for i in range(1, 6)], settings(), broken)
    assert ids(result) == [1, 2, 3, 4, 5] and result.reranked is False
    assert "reranking failed" in caplog.text


async def test_a_scorer_that_returns_the_wrong_number_of_scores_is_not_trusted() -> None:
    result = await rerank("q", [fused_hit(i) for i in range(1, 6)], settings(), lambda q, p: [1.0])
    assert ids(result) == [1, 2, 3, 4, 5] and result.reranked is False


async def test_a_scorer_that_takes_too_long_falls_back() -> None:
    def slow(query: str, passages: list[str]) -> list[float]:
        time.sleep(0.5)
        return [0.0] * len(passages)

    started = time.perf_counter()
    result = await rerank(
        "q", [fused_hit(i) for i in range(1, 4)], settings(rerank_timeout_seconds=0.05), slow
    )
    assert time.perf_counter() - started < 0.4
    assert result.reranked is False and ids(result) == [1, 2, 3]


async def test_scoring_runs_in_a_thread_and_the_event_loop_stays_free() -> None:
    main = threading.get_ident()
    seen: list[int] = []

    def score(query: str, passages: list[str]) -> list[float]:
        seen.append(threading.get_ident())
        time.sleep(0.3)
        return [0.0] * len(passages)

    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    task = asyncio.create_task(ticker())
    await rerank("q", [fused_hit(1)], settings(), score)
    task.cancel()
    assert seen and seen[0] != main
    assert ticks >= 10  # The loop kept running while the model "thought"


# ---- loading the model --------------------------------------------------------------------------


def loader_with(monkeypatch: pytest.MonkeyPatch, load: Any) -> _Loader:
    loader = _Loader()
    monkeypatch.setattr(loader, "_load", load)
    monkeypatch.setattr(rerank_module, "_loader", loader)
    return loader


def test_the_model_is_loaded_once_however_many_callers(monkeypatch: pytest.MonkeyPatch) -> None:
    loads: list[str] = []

    def load(name: str) -> Any:
        loads.append(name)
        time.sleep(0.05)
        return lambda q, p: [0.0] * len(p)

    loader = loader_with(monkeypatch, load)
    threads = [threading.Thread(target=loader.load, args=("m",)) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert loads == ["m"]
    assert loader.ready("m") is not None and loader.ready("other") is None


def test_a_failed_load_is_not_retried_at_once_but_is_later(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    attempts: list[int] = []

    def load(name: str) -> Any:
        attempts.append(1)
        if len(attempts) == 1:
            raise OSError("no network")
        return lambda q, p: [0.0] * len(p)

    loader = loader_with(monkeypatch, load)
    with caplog.at_level(logging.WARNING, logger="app.rerank"):
        assert loader.load("m") is None
        assert loader.load("m") is None  # Within the retry window: no second attempt
    assert len(attempts) == 1 and "could not be loaded" in caplog.text
    monkeypatch.setattr(rerank_module, "LOAD_RETRY_SECONDS", 0.0)
    assert loader.load("m") is not None and len(attempts) == 2


def test_a_missing_package_is_a_fallback_not_a_crash(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)  # import raises ImportError
    monkeypatch.setattr(rerank_module, "_loader", _Loader())
    with caplog.at_level(logging.WARNING, logger="app.rerank"):
        assert load_scorer(settings(rerank_enabled=True, rerank_model="m")) is None
    assert "could not be loaded" in caplog.text


def test_enabled_without_a_model_name_is_a_warning_and_a_fallback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="app.rerank"):
        assert load_scorer(settings(rerank_enabled=True, rerank_model="")) is None
    assert "RERANK_MODEL is empty" in caplog.text
    assert load_scorer(settings(rerank_enabled=False, rerank_model="m")) is None


async def test_a_question_never_waits_for_a_load_and_a_later_one_gets_the_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = threading.Event()
    started = threading.Event()

    def load(name: str) -> Any:
        started.set()
        release.wait(5)
        return lambda q, p: [float(len(p) - i) for i in range(len(p))]

    loader_with(monkeypatch, load)
    cfg = settings(rerank_enabled=True, rerank_model="m")
    fused = [fused_hit(i) for i in range(1, 4)]

    began = time.perf_counter()
    first = await rerank("q", fused, cfg)  # Starts the load in the background, does not wait
    assert time.perf_counter() - began < 0.5
    assert first.reranked is False and ids(first) == [1, 2, 3]
    assert started.wait(2)
    second = await rerank("q", fused, cfg)  # Still loading: still the search order, still instant
    assert second.reranked is False

    release.set()
    for _ in range(100):
        if rerank_module._loader.ready("m") is not None:
            break
        await asyncio.sleep(0.02)
    third = await rerank("q", fused, cfg)
    assert third.reranked is True and ids(third) == [1, 2, 3]  # The fake scores 3, 2, 1


async def test_warm_up_loads_the_model_and_says_whether_it_worked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loader_with(monkeypatch, lambda name: lambda q, p: [0.0] * len(p))
    assert await warm_up(settings(rerank_enabled=True, rerank_model="m")) is True
    loader_with(monkeypatch, lambda name: (_ for _ in ()).throw(OSError("offline")))
    assert await warm_up(settings(rerank_enabled=True, rerank_model="m")) is False
    assert await warm_up(settings(rerank_enabled=False)) is False
