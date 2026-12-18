"""services/llm.py with a scripted provider: fallback, usage, errors and cancellation."""

import logging
from typing import Any

import pytest

from app.core.config import Settings
from app.core.errors import AppError
from app.services.llm import LLMClient, Message, Usage, classify, configure_tracing
from app.services.throttle import ThrottleError
from tests.fake_llm import (
    FakeCompleter,
    bad_request_error,
    chunk,
    rate_limit_error,
    response,
    unavailable_error,
)

PRIMARY = "gemini/primary"
FALLBACK = "groq/fallback"
MESSAGES: list[Message] = [
    {"role": "system", "content": "Be brief."},
    {"role": "user", "content": "What does main do?"},
]


def settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "llm_model": PRIMARY,
        "llm_fallback": FALLBACK,
        "gemini_api_key": "gem-key",
        "groq_api_key": "groq-key",
    }
    return Settings(**{**base, **overrides})  # type: ignore[arg-type]


def client(completer: FakeCompleter, **overrides: Any) -> LLMClient:
    return LLMClient(settings=settings(**overrides), completer=completer)


async def collect(stream: Any) -> list[str]:
    return [delta async for delta in stream]


class FakeThrottle:
    """Refuses the listed providers' buckets, like an empty token bucket would."""

    def __init__(self, empty: dict[str, float]) -> None:
        self.empty = empty
        self.acquired: list[tuple[str, int, float]] = []

    async def acquire(self, provider: str, tokens: int = 0, *, wait: float = 0.0) -> None:
        self.acquired.append((provider, tokens, wait))
        if provider in self.empty:
            raise ThrottleError(provider, self.empty[provider])


# ---- streaming ---------------------------------------------------------------------------


async def test_a_stream_yields_deltas_then_reports_model_and_usage() -> None:
    fake = FakeCompleter({PRIMARY: [chunk("Hel"), chunk("lo"), chunk(None, usage=(120, 8))]})
    stream = client(fake).complete_stream(MESSAGES)
    assert await collect(stream) == ["Hel", "lo"]
    assert stream.model == PRIMARY
    assert stream.usage == Usage(tokens_in=120, tokens_out=8)
    assert stream.fell_back is False
    assert fake.models_called == [PRIMARY]


async def test_the_request_asks_for_streamed_usage_and_never_retries_a_429_in_place() -> None:
    fake = FakeCompleter({PRIMARY: [chunk("x")]})
    await collect(client(fake, llm_max_output_tokens=300).complete_stream(MESSAGES))
    call = fake.calls[0]
    assert call["stream"] is True and call["stream_options"] == {"include_usage": True}
    assert call["num_retries"] == 0 and call["max_tokens"] == 300
    assert call["messages"] == MESSAGES


async def test_usage_is_estimated_when_the_provider_sends_none() -> None:
    fake = FakeCompleter({PRIMARY: [chunk("abcdefgh")]})  # 8 chars = 2 tokens out
    stream = client(fake).complete_stream(MESSAGES)
    await collect(stream)
    # "Be brief." is 3 tokens and "What does main do?" is 5, at four characters a token.
    assert stream.usage == Usage(tokens_in=8, tokens_out=2)


async def test_each_provider_gets_its_own_key() -> None:
    fake = FakeCompleter({PRIMARY: rate_limit_error(), FALLBACK: [chunk("ok")]})
    await collect(client(fake).complete_stream(MESSAGES))
    assert [(c["model"], c["api_key"]) for c in fake.calls] == [
        (PRIMARY, "gem-key"),
        (FALLBACK, "groq-key"),
    ]


@pytest.mark.parametrize("error", [rate_limit_error(), unavailable_error()])
async def test_a_failing_primary_falls_back_before_the_first_token(error: Exception) -> None:
    fake = FakeCompleter({PRIMARY: error, FALLBACK: [chunk("from "), chunk("groq")]})
    stream = client(fake).complete_stream(MESSAGES)
    assert await collect(stream) == ["from ", "groq"]
    assert (stream.model, stream.fell_back) == (FALLBACK, True)
    assert fake.models_called == [PRIMARY, FALLBACK]


async def test_a_stream_that_fails_before_any_text_also_falls_back() -> None:
    fake = FakeCompleter({PRIMARY: ([], rate_limit_error()), FALLBACK: [chunk("ok")]})
    stream = client(fake).complete_stream(MESSAGES)
    assert await collect(stream) == ["ok"]
    assert stream.fell_back is True
    assert fake.streams[0].closed  # The failed upstream was closed


async def test_a_local_throttle_moves_on_to_the_fallback_without_calling_the_primary() -> None:
    fake = FakeCompleter({PRIMARY: [chunk("never")], FALLBACK: [chunk("ok")]})
    throttle = FakeThrottle({"gemini-chat": 12.0})
    llm = LLMClient(settings=settings(), completer=fake, throttle=throttle)  # type: ignore[arg-type]
    stream = llm.complete_stream(MESSAGES, wait=1.5)
    assert await collect(stream) == ["ok"]
    assert fake.models_called == [FALLBACK]
    assert [(p, w) for p, _, w in throttle.acquired] == [("gemini-chat", 1.5), ("groq", 1.5)]
    # The estimate covers the prompt (8 tokens) and the largest answer the call may produce.
    assert throttle.acquired[0][1] == 8 + 1024


async def test_once_text_was_sent_a_failure_ends_the_stream_instead_of_switching() -> None:
    fake = FakeCompleter(
        {PRIMARY: ([chunk("partial ")], unavailable_error()), FALLBACK: [chunk("other")]}
    )
    stream = client(fake).complete_stream(MESSAGES)
    seen: list[str] = []
    with pytest.raises(AppError) as caught:
        async for delta in stream:
            seen.append(delta)
    assert seen == ["partial "]
    assert caught.value.code == "llm_unavailable" and caught.value.status == 503
    assert fake.models_called == [PRIMARY]  # No second answer glued onto the first


async def test_both_models_rate_limited_gives_a_429_with_retry_after() -> None:
    fake = FakeCompleter({PRIMARY: rate_limit_error(), FALLBACK: rate_limit_error()})
    with pytest.raises(AppError) as caught:
        await collect(client(fake).complete_stream(MESSAGES))
    error = caught.value
    assert (error.code, error.status) == ("llm_rate_limited", 429)
    assert int(error.headers["Retry-After"]) >= 1


async def test_both_models_throttled_uses_the_shortest_honest_retry_after() -> None:
    fake = FakeCompleter({PRIMARY: [chunk("x")], FALLBACK: [chunk("x")]})
    throttle = FakeThrottle({"gemini-chat": 40.2, "groq": 7.0})
    llm = LLMClient(settings=settings(), completer=fake, throttle=throttle)  # type: ignore[arg-type]
    with pytest.raises(AppError) as caught:
        await collect(llm.complete_stream(MESSAGES))
    assert caught.value.code == "llm_rate_limited"
    assert caught.value.headers["Retry-After"] == "41"  # The longest wait of the two
    assert fake.calls == []


async def test_a_bad_request_is_not_retried_on_the_fallback() -> None:
    fake = FakeCompleter({PRIMARY: bad_request_error(), FALLBACK: [chunk("x")]})
    with pytest.raises(AppError) as caught:
        await collect(client(fake).complete_stream(MESSAGES))
    assert caught.value.code == "llm_unavailable"
    assert fake.models_called == [PRIMARY]


async def test_error_messages_never_leak_provider_text(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeCompleter({PRIMARY: rate_limit_error(), FALLBACK: unavailable_error()})
    with caplog.at_level(logging.WARNING), pytest.raises(AppError) as caught:
        await collect(client(fake).complete_stream(MESSAGES))
    assert "AIza" not in caught.value.message and "overloaded" not in caught.value.message
    assert caught.value.code == "llm_unavailable"


async def test_closing_a_stream_cancels_the_upstream_request() -> None:
    fake = FakeCompleter({PRIMARY: [chunk("a"), chunk("b"), chunk("c")]})
    stream = client(fake).complete_stream(MESSAGES)
    async for delta in stream:
        assert delta == "a"
        break
    await stream.aclose()
    assert fake.streams[0].closed is True


async def test_nothing_configured_is_llm_unavailable() -> None:
    llm = LLMClient(settings=settings(llm_model="", llm_fallback=""), completer=FakeCompleter({}))
    with pytest.raises(AppError) as caught:
        await collect(llm.complete_stream(MESSAGES))
    assert caught.value.code == "llm_unavailable"


async def test_a_primary_alone_works_without_a_fallback() -> None:
    fake = FakeCompleter({PRIMARY: rate_limit_error()})
    with pytest.raises(AppError) as caught:
        await collect(client(fake, llm_fallback="").complete_stream(MESSAGES))
    assert caught.value.code == "llm_rate_limited"


# ---- complete ----------------------------------------------------------------------------


async def test_complete_returns_text_model_and_usage() -> None:
    fake = FakeCompleter({PRIMARY: response("A summary.", usage=(200, 12))})
    result = await client(fake).complete(MESSAGES)
    assert (result.text, result.model, result.fell_back) == ("A summary.", PRIMARY, False)
    assert result.usage == Usage(200, 12)
    assert fake.calls[0]["stream"] is False and "response_format" not in fake.calls[0]


async def test_json_mode_asks_for_a_json_object() -> None:
    fake = FakeCompleter({PRIMARY: response('{"a": 1}')})
    await client(fake).complete(MESSAGES, json_mode=True)
    assert fake.calls[0]["response_format"] == {"type": "json_object"}


async def test_complete_falls_back_on_429_and_reports_which_model_answered() -> None:
    fake = FakeCompleter({PRIMARY: rate_limit_error(), FALLBACK: response("ok", usage=None)})
    result = await client(fake).complete(MESSAGES)
    assert (result.model, result.fell_back, result.text) == (FALLBACK, True, "ok")
    assert result.usage == Usage(tokens_in=8, tokens_out=1)  # Estimated: the provider sent none


async def test_complete_raises_the_user_safe_error_when_everything_fails() -> None:
    fake = FakeCompleter({PRIMARY: unavailable_error(), FALLBACK: unavailable_error()})
    with pytest.raises(AppError) as caught:
        await client(fake).complete(MESSAGES)
    assert (caught.value.code, caught.value.status) == ("llm_unavailable", 503)


async def test_complete_throttles_per_provider_and_falls_back() -> None:
    fake = FakeCompleter({PRIMARY: response("no"), FALLBACK: response("yes")})
    throttle = FakeThrottle({"gemini-chat": 5.0})
    llm = LLMClient(settings=settings(), completer=fake, throttle=throttle)  # type: ignore[arg-type]
    assert (await llm.complete(MESSAGES, wait=0)).text == "yes"


# ---- classification and tracing -------------------------------------------------------------


def test_classify() -> None:
    assert classify(rate_limit_error()) == "rate_limited"
    assert classify(ThrottleError("groq", 3)) == "rate_limited"
    assert classify(unavailable_error()) == "unavailable"
    assert classify(bad_request_error()) == "fatal"
    assert classify(ValueError("x")) == "fatal"


def test_tracing_is_a_noop_without_langfuse_keys() -> None:
    assert configure_tracing(settings()) is False
    assert configure_tracing(settings(langfuse_public_key="pk")) is False  # Needs both keys


def test_tracing_with_keys_but_no_package_is_skipped_with_a_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("app.services.llm.importlib.util.find_spec", lambda name: None)
    with caplog.at_level(logging.WARNING, logger="app.llm"):
        enabled = configure_tracing(settings(langfuse_public_key="pk", langfuse_secret_key="sk"))
    assert enabled is False and "langfuse" in caplog.text.lower()
