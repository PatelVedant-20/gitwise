"""The only way the app talks to an LLM: LiteLLM, with a fallback model and free-tier throttling.

One of the four modules allowed to make network calls. Model names come from settings
(LLM_MODEL, LLM_FALLBACK); the provider prefix of the model id ("gemini/", "groq/") picks the
API key and the throttle bucket.

A call goes to the primary model first. If that is throttled locally, rate limited (429),
down or timing out, the same request goes to the fallback. A stream can only switch before
its first token: once text has reached the caller, a failure ends the stream with an error.
Cost is logged as tokens only, because the free tiers have no price.
"""

import importlib.util
import logging
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

import litellm
from litellm import exceptions as lx

from app.core.config import Settings
from app.core.errors import AppError
from app.services.throttle import GEMINI_CHAT, GROQ, Throttle, ThrottleError
from app.services.tokens import estimate_tokens

logger = logging.getLogger("app.llm")

# How the throttle names each LiteLLM provider prefix.
THROTTLE_BY_PROVIDER = {"gemini": GEMINI_CHAT, "groq": GROQ}
# Seconds a call may wait for a free slot before moving on to the fallback.
DEFAULT_WAIT_SECONDS = 2.0

Failure = Literal["rate_limited", "unavailable", "fatal"]


class Message(TypedDict):
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class Usage:
    tokens_in: int = 0
    tokens_out: int = 0


@dataclass(frozen=True)
class Completion:
    text: str
    model: str
    usage: Usage
    fell_back: bool = False


def unavailable() -> AppError:
    return AppError("llm_unavailable", "The AI assistant is not available right now.", 503)


def rate_limited(retry_after: float) -> AppError:
    seconds = max(int(retry_after + 0.999), 1)
    return AppError(
        "llm_rate_limited",
        f"The AI assistant is busy. Please try again in about {seconds} seconds.",
        429,
        {"Retry-After": str(seconds)},
    )


def classify(exc: BaseException) -> Failure:
    """Decide what a provider error means: try the fallback, or give up."""
    if isinstance(exc, ThrottleError | lx.RateLimitError):
        return "rate_limited"
    if isinstance(
        exc,
        lx.Timeout
        | lx.APIConnectionError
        | lx.ServiceUnavailableError
        | lx.InternalServerError
        | lx.BadGatewayError
        # A bad key or an unknown model on one provider must not take the other down.
        | lx.AuthenticationError
        | lx.NotFoundError
        | lx.PermissionDeniedError,
    ):
        return "unavailable"
    return "fatal"


def provider_of(model: str) -> str:
    return model.split("/", 1)[0] if "/" in model else ""


_TRACING_READY = False


def configure_tracing(settings: Settings) -> bool:
    """Send LiteLLM traces to Langfuse when both keys are set. A no-op otherwise."""
    global _TRACING_READY
    secret = settings.langfuse_secret_key.get_secret_value()
    if _TRACING_READY or not (settings.langfuse_public_key and secret):
        return _TRACING_READY
    if importlib.util.find_spec("langfuse") is None:
        logger.warning("LANGFUSE keys are set but the langfuse package is not installed")
        return False
    os.environ["LANGFUSE_PUBLIC_KEY"] = settings.langfuse_public_key
    os.environ["LANGFUSE_SECRET_KEY"] = secret
    if settings.langfuse_host:
        os.environ["LANGFUSE_HOST"] = settings.langfuse_host
    for callbacks in (litellm.success_callback, litellm.failure_callback):
        if "langfuse" not in callbacks:
            callbacks.append("langfuse")
    _TRACING_READY = True
    return True


# The LiteLLM entry point. Tests replace it with a fake that never touches the network.
Completer = Callable[..., Awaitable[Any]]


@dataclass
class _Attempt:
    model: str
    kwargs: dict[str, Any]


class LLMStream:
    """An async iterator of text deltas. After it ends, `model`, `usage` and `fell_back` are set.

    Call `aclose()` to cancel the upstream request, for example when the client went away.
    """

    def __init__(self, client: "LLMClient", messages: list[Message], wait: float) -> None:
        self._client = client
        self._messages = messages
        self._wait = wait
        self._upstream: Any = None
        self._iter: AsyncIterator[str] | None = None
        self.model: str | None = None
        self.usage = Usage()
        self.fell_back = False

    def __aiter__(self) -> AsyncIterator[str]:
        if self._iter is None:
            self._iter = self._run()
        return self._iter

    async def aclose(self) -> None:
        if self._iter is not None:
            await self._iter.aclose()  # type: ignore[attr-defined]
        await self._close_upstream()

    async def _close_upstream(self) -> None:
        upstream, self._upstream = self._upstream, None
        close = getattr(upstream, "aclose", None)
        if close is not None:
            try:
                await close()
            except Exception:  # Closing is best effort.
                logger.debug("closing the upstream stream failed", exc_info=True)

    async def _run(self) -> AsyncIterator[str]:
        client = self._client
        models = client.models()
        last: BaseException | None = None
        retry_after = 0.0
        for index, model in enumerate(models):
            started = time.perf_counter()
            yielded = False
            tokens_out_seen = 0
            usage: Usage | None = None
            try:
                await client.reserve(model, self._messages, self._wait)
                self._upstream = await client.completer(
                    **client.call_kwargs(model, self._messages, stream=True)
                )
                async for chunk in self._upstream:
                    chunk_usage = _usage_of(chunk)
                    if chunk_usage is not None:
                        usage = chunk_usage
                    delta = _delta_of(chunk)
                    if delta:
                        yielded = True
                        tokens_out_seen += estimate_tokens(delta)
                        yield delta
            except GeneratorExit:
                await self._close_upstream()
                raise
            except Exception as exc:
                await self._close_upstream()
                kind = classify(exc)
                if isinstance(exc, ThrottleError):
                    retry_after = max(retry_after, exc.retry_after)
                if yielded or kind == "fatal" or index == len(models) - 1:
                    raise client.to_app_error(exc, retry_after) from exc
                logger.warning(
                    "llm attempt failed, trying fallback",
                    extra={"model": model, "reason": kind, "error": type(exc).__name__},
                )
                last = exc
                continue
            await self._close_upstream()
            self.model = model
            self.fell_back = index > 0
            self.usage = usage or Usage(
                tokens_in=client.estimate_input(self._messages), tokens_out=tokens_out_seen
            )
            client.log_call(model, self.usage, started, self.fell_back, streamed=True)
            return
        raise client.to_app_error(last or RuntimeError("no model"), retry_after)


@dataclass
class LLMClient:
    settings: Settings
    throttle: Throttle | None = None
    completer: Completer = field(default=litellm.acompletion)

    def models(self) -> list[str]:
        models = [m for m in (self.settings.llm_model, self.settings.llm_fallback) if m]
        if not models:
            raise unavailable()
        return models

    def _api_key(self, model: str) -> str | None:
        key = {
            "gemini": self.settings.gemini_api_key,
            "groq": self.settings.groq_api_key,
        }.get(provider_of(model))
        return key.get_secret_value() or None if key is not None else None

    def call_kwargs(
        self, model: str, messages: list[Message], *, stream: bool, json_mode: bool = False
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": list(messages),
            "api_key": self._api_key(model),
            "timeout": self.settings.llm_timeout_seconds,
            "max_tokens": self.settings.llm_max_output_tokens,
            # Our own fallback is the retry. Retrying a 429 on the same model only burns quota.
            "num_retries": 0,
            "stream": stream,
        }
        if stream:
            kwargs["stream_options"] = {"include_usage": True}
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        return kwargs

    def estimate_input(self, messages: list[Message]) -> int:
        return sum(estimate_tokens(m["content"]) for m in messages)

    async def reserve(self, model: str, messages: list[Message], wait: float) -> None:
        """Take a slot from the model's provider bucket, or raise ThrottleError."""
        bucket = THROTTLE_BY_PROVIDER.get(provider_of(model))
        if self.throttle is None or bucket is None:
            return
        tokens = self.estimate_input(messages) + self.settings.llm_max_output_tokens
        await self.throttle.acquire(bucket, tokens, wait=wait)

    def to_app_error(self, exc: BaseException, retry_after: float = 0.0) -> AppError:
        if isinstance(exc, AppError):
            return exc
        kind = classify(exc)
        if kind == "rate_limited":
            return rate_limited(retry_after or 30.0)
        logger.error("llm call failed", extra={"error": type(exc).__name__}, exc_info=exc)
        return unavailable()

    def log_call(
        self, model: str, usage: Usage, started: float, fell_back: bool, *, streamed: bool
    ) -> None:
        # Tokens only: the free tiers have no price to log.
        logger.info(
            "llm call",
            extra={
                "model": model,
                "tokens_in": usage.tokens_in,
                "tokens_out": usage.tokens_out,
                "fell_back": fell_back,
                "streamed": streamed,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            },
        )

    def complete_stream(
        self, messages: list[Message], *, wait: float = DEFAULT_WAIT_SECONDS
    ) -> LLMStream:
        """Stream text deltas. `wait` is how long to sleep for a free slot before falling back."""
        configure_tracing(self.settings)
        return LLMStream(self, messages, wait)

    async def complete(
        self,
        messages: list[Message],
        *,
        json_mode: bool = False,
        wait: float = DEFAULT_WAIT_SECONDS,
    ) -> Completion:
        """One answer, not streamed. `json_mode` asks the model for a JSON object."""
        configure_tracing(self.settings)
        models = self.models()
        retry_after = 0.0
        last: BaseException | None = None
        for index, model in enumerate(models):
            started = time.perf_counter()
            try:
                await self.reserve(model, messages, wait)
                response = await self.completer(
                    **self.call_kwargs(model, messages, stream=False, json_mode=json_mode)
                )
            except Exception as exc:
                kind = classify(exc)
                if isinstance(exc, ThrottleError):
                    retry_after = max(retry_after, exc.retry_after)
                if kind == "fatal" or index == len(models) - 1:
                    raise self.to_app_error(exc, retry_after) from exc
                logger.warning(
                    "llm attempt failed, trying fallback",
                    extra={"model": model, "reason": kind, "error": type(exc).__name__},
                )
                last = exc
                continue
            text = _text_of(response)
            usage = _usage_of(response) or Usage(
                self.estimate_input(messages), estimate_tokens(text)
            )
            self.log_call(model, usage, started, index > 0, streamed=False)
            return Completion(text=text, model=model, usage=usage, fell_back=index > 0)
        raise self.to_app_error(last or RuntimeError("no model"), retry_after)


def _delta_of(chunk: Any) -> str:
    choices = getattr(chunk, "choices", None) or []
    if not choices:
        return ""
    delta = getattr(choices[0], "delta", None)
    content = getattr(delta, "content", None)
    return content if isinstance(content, str) else ""


def _text_of(response: Any) -> str:
    choices = getattr(response, "choices", None) or []
    if not choices:
        return ""
    content = getattr(getattr(choices[0], "message", None), "content", None)
    return content if isinstance(content, str) else ""


def _usage_of(obj: Any) -> Usage | None:
    usage = getattr(obj, "usage", None)
    if usage is None:
        return None
    tokens_in = getattr(usage, "prompt_tokens", None)
    tokens_out = getattr(usage, "completion_tokens", None)
    if not isinstance(tokens_in, int) or not isinstance(tokens_out, int):
        return None
    return Usage(tokens_in, tokens_out)


def build_llm(settings: Settings, throttle: Throttle | None = None) -> LLMClient:
    return LLMClient(settings=settings, throttle=throttle)


__all__ = [
    "Completion",
    "LLMClient",
    "LLMStream",
    "Message",
    "Usage",
    "build_llm",
    "classify",
    "configure_tracing",
]
