"""The embedding provider and the model completer, wrapped so every real result is cached.

Both wrap the app's own provider objects, so the real throttle and its daily limits still apply
underneath. With no inner provider (`None`) they are replay-only: anything not cached raises
CacheMiss, which is how scoring runs without ever touching the network.
"""

import hashlib
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any, cast

from app.services.embeddings import EmbeddingProvider, Vector
from app.services.throttle import ThrottleError
from evaluation.budget import CacheMiss, Ledger, RunMeter, RunPaused
from evaluation.cache import JsonCache, digest

DOCUMENT_TASK = "RETRIEVAL_DOCUMENT"
QUERY_TASK = "RETRIEVAL_QUERY"
EMBED_BATCH = 50  # Saved after every batch, so a stop loses at most one


def embed_key(model: str, task: str, text: str) -> str:
    return digest(
        {"model": model, "task": task, "sha256": hashlib.sha256(text.encode()).hexdigest()}
    )


class CachedEmbedder:
    """Satisfies EmbeddingProvider. Identical text with the same model is embedded only once,
    in this run or any earlier one."""

    def __init__(
        self,
        inner: EmbeddingProvider | None,
        cache: JsonCache,
        model: str,
        meter: RunMeter,
        ledger: Ledger,
    ) -> None:
        self._inner = inner
        self._cache = cache
        self._model = model
        self._meter = meter
        self._ledger = ledger

    def cached(self, texts: list[str], task: str = DOCUMENT_TASK) -> int:
        return len({t for t in texts if self._cache.has(embed_key(self._model, task, t))})

    def uncached(self, texts: list[str], task: str = DOCUMENT_TASK) -> int:
        return len({t for t in texts if not self._cache.has(embed_key(self._model, task, t))})

    async def embed_documents(self, texts: list[str]) -> list[Vector]:
        return await self._embed(texts, DOCUMENT_TASK)

    async def embed_query(self, text: str) -> Vector:
        return (await self._embed([text], QUERY_TASK))[0]

    async def _embed(self, texts: list[str], task: str) -> list[Vector]:
        keys = {text: embed_key(self._model, task, text) for text in texts}
        missing = [text for text in dict.fromkeys(texts) if not self._cache.has(keys[text])]
        if missing and self._inner is None:
            raise CacheMiss(f"{len(missing)} embedding text(s) were never fetched.")
        for start in range(0, len(missing), EMBED_BATCH):
            batch = missing[start : start + EMBED_BATCH]
            assert self._inner is not None
            self._meter.take_embed(len(batch))
            try:
                if task == QUERY_TASK:
                    vectors = [await self._inner.embed_query(text) for text in batch]
                else:
                    vectors = await self._inner.embed_documents(batch)
            except ThrottleError as error:
                self._meter.embed_texts -= len(batch)  # Not sent
                raise RunPaused(
                    f"embedding limit reached ({error.bucket or 'provider'})", error.retry_after
                ) from error
            for text, vector in zip(batch, vectors, strict=True):
                self._cache.put(keys[text], vector)
            self._ledger.record(embed_texts=len(batch))
        return [cast(Vector, self._cache.get(keys[text])) for text in texts]


def generation_key(kwargs: dict[str, Any]) -> str:
    """What decides an answer: the model and the exact prompt. Not the key or the timeout."""
    return digest(
        {
            "model": kwargs.get("model"),
            "messages": kwargs.get("messages"),
            "stream": bool(kwargs.get("stream")),
            "response_format": kwargs.get("response_format"),
            "max_tokens": kwargs.get("max_tokens"),
        }
    )


class _Replay:
    """A stored answer played back in the shape LiteLLM streams it."""

    def __init__(self, text: str, usage: tuple[int, int] | None) -> None:
        self._text = text
        self._usage = usage
        self.closed = False

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._generate()

    async def _generate(self) -> AsyncIterator[Any]:
        words = self._text.split(" ")
        for index, word in enumerate(words):
            piece = word if index == len(words) - 1 else word + " "
            yield SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content=piece))], usage=None
            )
        if self._usage is not None:
            yield SimpleNamespace(
                choices=[],
                usage=SimpleNamespace(
                    prompt_tokens=self._usage[0], completion_tokens=self._usage[1]
                ),
            )

    async def aclose(self) -> None:
        self.closed = True


def _usage_of(obj: Any) -> tuple[int, int] | None:
    usage = getattr(obj, "usage", None)
    prompt = getattr(usage, "prompt_tokens", None)
    completion = getattr(usage, "completion_tokens", None)
    if isinstance(prompt, int) and isinstance(completion, int):
        return prompt, completion
    return None


class CachedCompleter:
    """Stands in for litellm.acompletion. Every answer is stored by model and exact prompt, so
    asking the same thing again costs nothing."""

    def __init__(
        self, inner: Any | None, cache: JsonCache, meter: RunMeter, ledger: Ledger
    ) -> None:
        self._inner = inner
        self._cache = cache
        self._meter = meter
        self._ledger = ledger
        self.calls: list[str] = []  # The keys that went to the provider this run

    def is_cached(self, **kwargs: Any) -> bool:
        return self._cache.has(generation_key(kwargs))

    async def __call__(self, **kwargs: Any) -> Any:
        key = generation_key(kwargs)
        stored = self._cache.get(key)
        if stored is None:
            if self._inner is None:
                raise CacheMiss("An answer was never fetched. Run the real step first.")
            stored = await self._fetch(key, kwargs)
        usage = tuple(stored["usage"]) if stored.get("usage") else None
        if kwargs.get("stream"):
            return _Replay(stored["text"], usage)
        message = SimpleNamespace(content=stored["text"])
        counts = (
            SimpleNamespace(prompt_tokens=usage[0], completion_tokens=usage[1]) if usage else None
        )
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=counts)

    async def _fetch(self, key: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        assert self._inner is not None
        self._meter.take_gen()
        try:
            response = await self._inner(**kwargs)
            if kwargs.get("stream"):
                text, usage = "", None
                async for chunk in response:
                    choices = getattr(chunk, "choices", None) or []
                    if choices:
                        piece = getattr(getattr(choices[0], "delta", None), "content", None)
                        text += piece if isinstance(piece, str) else ""
                    usage = _usage_of(chunk) or usage
            else:
                choices = getattr(response, "choices", None) or []
                content = (
                    getattr(getattr(choices[0], "message", None), "content", None)
                    if choices
                    else None
                )
                text, usage = (content if isinstance(content, str) else ""), _usage_of(response)
        except ThrottleError as error:
            self._meter.gen_requests -= 1  # Not sent
            raise RunPaused(
                f"model limit reached ({error.bucket or 'provider'})", error.retry_after
            ) from error
        stored = {
            "text": text,
            "usage": list(usage) if usage else None,
            "model": kwargs.get("model"),
        }
        self._cache.put(key, stored)
        self.calls.append(key)
        self._ledger.record(gen_requests=1)
        return stored
