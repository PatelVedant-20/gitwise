"""Reordering the fused search results with a local cross-encoder, then fitting the prompt.

A cross-encoder reads the question and one chunk together and scores how well the chunk
answers it, which is more accurate than comparing two separately made vectors. It is slow
(a few seconds on a CPU for 30 chunks), so it only runs on the short list that search returns.

The model is optional and local: `RERANK_ENABLED`, `RERANK_MODEL` and the `rerank` extra
(`uv sync --extra rerank`). When it is off, not installed, still downloading, too slow or
failing, the fused search order is used as it is, and that is logged. Reranking can only make
an answer better, never make it impossible.

The model weights come from the Hugging Face hub the first time the model loads. That download
is the one network call in this module (see ADR-0013).
"""

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.core.config import Settings
from app.services.embedding_stage import embedding_text
from app.services.retrieval import FusedHit
from app.services.tokens import estimate_tokens

logger = logging.getLogger("app.rerank")

# Each chunk goes into the prompt under a header such as "### path:L10-L42", about this long.
HEADER_TOKENS = 20
# After a failed load (no network, missing package) wait this long before trying again.
LOAD_RETRY_SECONDS = 300.0
# The model reads at most this many tokens of a chunk.
MODEL_MAX_LENGTH = 512

# Scores one question against many passages. Higher means a better answer. It is blocking and
# CPU bound, so it is always called in a thread.
Scorer = Callable[[str, list[str]], list[float]]


@dataclass(frozen=True)
class RankedChunk:
    hit: FusedHit
    # None when the chunk kept its fused position because reranking did not run.
    rerank_score: float | None


@dataclass(frozen=True)
class RerankResult:
    chunks: list[RankedChunk]
    reranked: bool
    tokens: int
    seconds: float = 0.0


class _Loader:
    """Loads the cross-encoder once per process and remembers a failed load for a while."""

    def __init__(self) -> None:
        self._lock = threading.Lock()  # Held while a load runs
        self._state = threading.Lock()  # Guards the fields below, briefly
        self._predict_lock = threading.Lock()
        self._scorer: Scorer | None = None
        self._model_name: str | None = None
        self._failed_at: float | None = None
        self._loading = False

    def ready(self, model_name: str) -> Scorer | None:
        """The scorer if it is loaded. Never waits and never starts a load."""
        with self._state:
            return self._scorer if self._model_name == model_name else None

    def load(self, model_name: str) -> Scorer | None:
        """Load the model, waiting for it. A failed load is not retried for a few minutes."""
        with self._lock:
            with self._state:
                if self._scorer is not None and self._model_name == model_name:
                    return self._scorer
                if self._failed_at is not None and (
                    time.monotonic() - self._failed_at < LOAD_RETRY_SECONDS
                ):
                    return None
                self._loading = True
            try:
                scorer = self._load(model_name)
            except Exception as exc:
                with self._state:
                    self._scorer, self._model_name = None, None
                    self._failed_at = time.monotonic()
                    self._loading = False
                logger.warning(
                    "reranker could not be loaded; using the search order",
                    extra={"model": model_name, "error": type(exc).__name__},
                )
                return None
            with self._state:
                self._scorer, self._model_name = scorer, model_name
                self._failed_at = None
                self._loading = False
            return scorer

    def load_in_background(self, model_name: str) -> None:
        """Start loading unless it is loaded, loading, or failed a moment ago."""
        with self._state:
            if self._loading or self._model_name == model_name:
                return
            if self._failed_at is not None and (
                time.monotonic() - self._failed_at < LOAD_RETRY_SECONDS
            ):
                return
            self._loading = True  # Claimed here so two questions do not start two loads
        threading.Thread(target=self._background, args=(model_name,), daemon=True).start()

    def _background(self, model_name: str) -> None:
        with self._state:
            self._loading = False  # load() sets it again under its own lock
        self.load(model_name)

    def _load(self, model_name: str) -> Scorer:
        # Imported here so the app starts, and tests run, without the heavy extra installed.
        from sentence_transformers import CrossEncoder

        started = time.perf_counter()
        model = CrossEncoder(model_name, device="cpu", max_length=MODEL_MAX_LENGTH)
        logger.info(
            "reranker loaded",
            extra={"model": model_name, "seconds": round(time.perf_counter() - started, 2)},
        )

        def score(query: str, passages: list[str]) -> list[float]:
            pairs: list[tuple[str, str]] = [(query, passage) for passage in passages]
            # One prediction at a time: two at once would only fight for the same CPU cores.
            with self._predict_lock:
                result: Any = model.predict(pairs, batch_size=16, show_progress_bar=False)
            return [float(value) for value in result]

        return score

    def reset(self) -> None:
        with self._state:
            self._scorer = None
            self._model_name = None
            self._failed_at = None
            self._loading = False


_loader = _Loader()


def load_scorer(settings: Settings, *, wait: bool = True) -> Scorer | None:
    """The cross-encoder scorer, or None when reranking is off or the model is unavailable.

    With `wait=False` (a question being answered) it never blocks: if the model is not loaded
    yet it starts loading in the background and returns None, so that question keeps the
    search order and a later one gets the model.
    """
    if not settings.rerank_enabled:
        return None
    if not settings.rerank_model:
        logger.warning("RERANK_ENABLED is set but RERANK_MODEL is empty; using the search order")
        return None
    if wait:
        return _loader.load(settings.rerank_model)
    scorer = _loader.ready(settings.rerank_model)
    if scorer is None:
        _loader.load_in_background(settings.rerank_model)
    return scorer


async def warm_up(settings: Settings) -> bool:
    """Load the model now, off the event loop, so the first question does not wait for it.

    Loading can take over a minute the first time (the weights are downloaded). Returns
    whether a model is ready.
    """
    return await asyncio.to_thread(load_scorer, settings) is not None


def select_within_budget(
    ranked: list[RankedChunk], top_n: int, max_tokens: int
) -> tuple[list[RankedChunk], int]:
    """The best chunks, in order, that fit: at most `top_n`, at most `max_tokens` in total.

    A chunk too big for what is left is skipped and a smaller, lower ranked one may take its
    place. The best chunk is always kept, even if it alone is over budget, so a question
    always has something to be answered from.
    """
    chosen: list[RankedChunk] = []
    used = 0
    for chunk in ranked:
        if len(chosen) >= top_n:
            break
        cost = estimate_tokens(chunk.hit.hit.content) + HEADER_TOKENS
        if used + cost > max_tokens and chosen:
            continue
        chosen.append(chunk)
        used += cost
    return chosen, used


async def rerank(
    query: str,
    fused: list[FusedHit],
    settings: Settings,
    scorer: Scorer | None = None,
) -> RerankResult:
    """Order `fused` by how well each chunk answers `query`, and cut it to fit the prompt.

    `scorer` is for tests; normally the local cross-encoder is used when it is enabled.
    """
    top_n = max(settings.rerank_top_n, 1)
    started = time.perf_counter()
    if not fused:
        return RerankResult([], reranked=False, tokens=0)
    # Only the best of the fused results are worth the model's time.
    fused = fused[: max(settings.rerank_candidates, top_n)]
    scorer = scorer or load_scorer(settings, wait=False)

    scores: list[float] | None = None
    if scorer is not None:
        passages = [embedding_text(f.hit.path, f.hit.symbol, f.hit.content) for f in fused]
        try:
            scores = await asyncio.wait_for(
                asyncio.to_thread(scorer, query, passages), settings.rerank_timeout_seconds
            )
            if len(scores) != len(fused):
                raise ValueError("scorer returned the wrong number of scores")
        except Exception as exc:
            scores = None
            logger.warning(
                "reranking failed; using the search order",
                extra={"error": type(exc).__name__, "chunks": len(fused)},
            )

    if scores is None:
        ranked = [RankedChunk(f, None) for f in fused]
    else:
        # Stable: equal scores keep their fused order.
        order = sorted(range(len(fused)), key=lambda i: -scores[i])
        ranked = [RankedChunk(fused[i], scores[i]) for i in order]

    chosen, tokens = select_within_budget(ranked, top_n, settings.rerank_max_tokens)
    seconds = time.perf_counter() - started
    logger.info(
        "reranked" if scores is not None else "kept search order",
        extra={
            "candidates": len(fused),
            "kept": len(chosen),
            "tokens": tokens,
            "seconds": round(seconds, 3),
        },
    )
    return RerankResult(chosen, reranked=scores is not None, tokens=tokens, seconds=seconds)
