"""Embeddings for code chunks and questions. One of the four modules allowed network calls.

`gemini-embedding-001` is asked for 768 dimensions through LiteLLM (`dimensions` becomes
Gemini's `outputDimensionality`, `task_type` becomes `taskType`; ADR-0005). Reduced-size
vectors come back un-normalised, so every vector is L2-normalised here, and every vector is
checked to have exactly 768 finite floats before it can reach the database.

Quota is handled in layers. The token bucket (`gemini-embed`) keeps us under the free tier
before a request is sent, and a batch takes from it once however often it is retried. If Gemini
still answers 429, the delay it asks for (Retry-After, or the "retry in 34s" in its message) is
honoured: a short one is slept, a long one stops the batch at once and blocks the bucket so no
other worker sends a request that is sure to be rejected. Without a stated delay the batch is
retried with exponential backoff up to a hard cap. Either way it ends as a `ThrottleError`,
which callers treat as "pause and come back" and not as a failure.
"""

import asyncio
import logging
import math
import re
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import litellm
from litellm import exceptions as lx

from app.core.config import Settings
from app.core.errors import AppError
from app.models.code_chunk import EMBEDDING_DIM
from app.services.llm import classify
from app.services.throttle import GEMINI_EMBED, Throttle, ThrottleError
from app.services.tokens import estimate_tokens

logger = logging.getLogger("app.embeddings")

DOCUMENT_TASK = "RETRIEVAL_DOCUMENT"
QUERY_TASK = "RETRIEVAL_QUERY"
# gemini-embedding-001 reads at most 2048 tokens per text. Chunks are capped well below that,
# so this only catches a pathological input instead of failing the whole batch.
MAX_TEXT_CHARS = 8000
# A provider-stated delay longer than this is not waited out here: it is a pause for the job.
MAX_STATED_DELAY = 24 * 3600.0
# When Gemini says 429 and gives no delay, this is how long callers are told to wait.
RATE_LIMIT_RETRY_AFTER = 60.0
BACKOFF_BASE_SECONDS = 1.0

Vector = list[float]
Embedder = Callable[..., Awaitable[Any]]


class EmbeddingError(AppError):
    """The provider returned something unusable, or failed in a way retrying cannot fix."""

    def __init__(self, message: str = "Could not create embeddings right now.") -> None:
        super().__init__("embedding_failed", message, 502)


class EmbeddingProvider(Protocol):
    async def embed_documents(self, texts: list[str]) -> list[Vector]:
        """Embed chunks (RETRIEVAL_DOCUMENT). One vector per text, in order."""
        ...

    async def embed_query(self, text: str) -> Vector:
        """Embed a question (RETRIEVAL_QUERY)."""
        ...


def normalize(vector: Vector) -> Vector:
    """Scale to unit length. Raises EmbeddingError for a vector that has no direction."""
    norm = math.sqrt(sum(value * value for value in vector))
    if not math.isfinite(norm) or norm == 0.0:
        raise EmbeddingError()
    return [value / norm for value in vector]


def validate_vector(vector: object) -> Vector:
    """Exactly EMBEDDING_DIM finite numbers, or EmbeddingError."""
    if not isinstance(vector, list | tuple) or len(vector) != EMBEDDING_DIM:
        size = len(vector) if isinstance(vector, list | tuple) else None
        logger.error(
            "embedding has the wrong size", extra={"size": size, "expected": EMBEDDING_DIM}
        )
        raise EmbeddingError()
    numbers: Vector = []
    for value in vector:
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
        ):
            logger.error("embedding holds a non-finite or non-numeric value")
            raise EmbeddingError()
        numbers.append(float(value))
    return numbers


_RETRY_IN_MESSAGE = re.compile(r"retry in (\d+(?:\.\d+)?)\s*s", re.IGNORECASE)
_RETRY_DELAY_FIELD = re.compile(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"')


def retry_after_of(exc: BaseException) -> float | None:
    """The delay a 429 asks for, in seconds, or None when it states none.

    Looks at the Retry-After header first, then at the wording Gemini uses in the body.
    """
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or getattr(exc, "litellm_response_headers", None)
    value = None
    if headers is not None:
        try:
            value = headers.get("retry-after") or headers.get("Retry-After")
        except AttributeError:
            value = None
    if value is not None:
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            seconds = None
        if seconds is not None and seconds >= 0:
            return min(seconds, MAX_STATED_DELAY)
    text = str(exc)
    for pattern in (_RETRY_IN_MESSAGE, _RETRY_DELAY_FIELD):
        found = pattern.search(text)
        if found:
            return min(float(found.group(1)), MAX_STATED_DELAY)
    return None


def backoff_delay(attempt: int, cap: float) -> float:
    """Seconds to pause after failed attempt number `attempt` (1-based): 1, 2, 4, ... up to cap."""
    return float(min(BACKOFF_BASE_SECONDS * 2 ** (attempt - 1), cap))


def _clean(text: str) -> str:
    # The API rejects empty input, and one empty chunk must not sink a whole batch.
    return text[:MAX_TEXT_CHARS] if text.strip() else "(empty)"


class GeminiEmbeddingProvider:
    def __init__(
        self,
        settings: Settings,
        throttle: Throttle | None = None,
        *,
        embedder: Embedder = litellm.aembedding,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        wait: float | None = None,
    ) -> None:
        self._settings = settings
        self._throttle = throttle
        self._embedder = embedder
        self._sleep = sleep
        self._wait = settings.embed_inline_wait_seconds if wait is None else wait

    async def embed_documents(self, texts: list[str]) -> list[Vector]:
        vectors: list[Vector] = []
        size = max(1, min(self._settings.embed_batch_size, 100))
        for start in range(0, len(texts), size):
            batch = [_clean(text) for text in texts[start : start + size]]
            vectors.extend(await self._embed_batch(batch, DOCUMENT_TASK))
        return vectors

    async def embed_query(self, text: str) -> Vector:
        (vector,) = await self._embed_batch([_clean(text)], QUERY_TASK)
        return vector

    async def _embed_batch(self, texts: list[str], task_type: str) -> list[Vector]:
        model = self._settings.embed_model
        if not model:
            raise AppError("llm_unavailable", "The AI assistant is not available right now.", 503)
        tokens = sum(estimate_tokens(text) for text in texts)
        attempts = max(1, self._settings.embed_max_attempts)
        cap = self._settings.embed_backoff_cap_seconds
        # The batch takes from the limits once. Retrying it must not charge the daily limit
        # again, and a batch that gave up is refunded: the provider did not count it.
        if self._throttle is not None:
            await self._throttle.acquire(GEMINI_EMBED, tokens, requests=len(texts), wait=self._wait)
        try:
            for attempt in range(1, attempts + 1):
                try:
                    response = await self._embedder(
                        model=model,
                        input=texts,
                        task_type=task_type,
                        dimensions=EMBEDDING_DIM,
                        api_key=self._settings.gemini_api_key.get_secret_value() or None,
                        timeout=self._settings.llm_timeout_seconds,
                    )
                except Exception as exc:
                    kind = classify(exc)
                    if kind == "fatal" or isinstance(
                        exc, lx.AuthenticationError | lx.NotFoundError
                    ):
                        logger.error(
                            "embedding request rejected", extra={"error": type(exc).__name__}
                        )
                        raise EmbeddingError() from exc
                    stated = retry_after_of(exc) if kind == "rate_limited" else None
                    if stated is not None and stated > cap:
                        # Too long to wait here. Stop, and tell everyone else not to try.
                        logger.info("embedding told to wait", extra={"delay": stated})
                        await self._block(stated)
                        raise ThrottleError(GEMINI_EMBED, stated, "provider") from exc
                    if attempt == attempts:
                        logger.warning(
                            "embedding gave up after retries",
                            extra={"reason": kind, "attempts": attempts},
                        )
                        if kind == "rate_limited":
                            delay = stated if stated is not None else RATE_LIMIT_RETRY_AFTER
                            await self._block(delay)
                            raise ThrottleError(GEMINI_EMBED, delay, "provider") from exc
                        raise EmbeddingError() from exc
                    delay = stated if stated is not None else backoff_delay(attempt, cap)
                    logger.info(
                        "embedding retry",
                        extra={"reason": kind, "attempt": attempt, "delay": delay},
                    )
                    await self._sleep(delay)
                    continue
                return self._parse(response, len(texts))
            raise EmbeddingError()  # Unreachable: the loop always returns or raises.
        except Exception:
            await self._refund(tokens, len(texts))
            raise

    async def _block(self, seconds: float) -> None:
        if self._throttle is not None:
            await self._throttle.block(GEMINI_EMBED, seconds)

    async def _refund(self, tokens: int, requests: int) -> None:
        if self._throttle is not None:
            try:
                await self._throttle.refund(GEMINI_EMBED, tokens, requests)
            except Exception:
                logger.warning("could not refund the embedding quota", exc_info=True)

    def _parse(self, response: Any, expected: int) -> list[Vector]:
        rows = sorted(getattr(response, "data", None) or [], key=lambda row: row["index"])
        if len(rows) != expected:
            logger.error("embedding count mismatch", extra={"got": len(rows), "expected": expected})
            raise EmbeddingError()
        usage = getattr(response, "usage", None)
        logger.info(
            "embedded",
            extra={"texts": expected, "tokens_in": getattr(usage, "prompt_tokens", None)},
        )
        return [normalize(validate_vector(row["embedding"])) for row in rows]


def build_embedder(settings: Settings, throttle: Throttle | None = None) -> EmbeddingProvider:
    return GeminiEmbeddingProvider(settings, throttle)
