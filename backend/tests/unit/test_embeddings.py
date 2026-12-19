"""services/embeddings.py with a scripted provider: shape, batching, backoff and validation."""

import json
import math
from typing import Any

import httpx
import litellm
import pytest
import respx

from app.core.config import Settings
from app.core.errors import AppError
from app.services.embeddings import (
    MAX_TEXT_CHARS,
    EmbeddingError,
    EmbeddingProvider,
    GeminiEmbeddingProvider,
    backoff_delay,
    normalize,
    retry_after_of,
)
from app.services.throttle import ThrottleError
from tests.fake_embeddings import FakeEmbedder, FakeEmbeddingProvider, embedding_response
from tests.fake_llm import (
    bad_request_error,
    rate_limit_error,
    unavailable_error,
)

MODEL = "gemini/gemini-embedding-001"


def settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {"embed_model": MODEL, "gemini_api_key": "gem-key"}
    return Settings(**{**base, **overrides})  # type: ignore[arg-type]


class Sleeper:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


def provider(
    embedder: FakeEmbedder, sleeper: Sleeper | None = None, **overrides: Any
) -> GeminiEmbeddingProvider:
    return GeminiEmbeddingProvider(
        settings(**overrides), embedder=embedder, sleep=sleeper or Sleeper()
    )


class FakeThrottle:
    def __init__(self, refuse: bool = False) -> None:
        self.refuse = refuse
        self.acquired: list[tuple[str, int, int, float]] = []
        self.blocked: list[tuple[str, float]] = []
        self.refunded: list[tuple[str, int, int]] = []

    async def acquire(
        self, name: str, tokens: int = 0, *, requests: int = 1, wait: float = 0.0
    ) -> None:
        self.acquired.append((name, tokens, requests, wait))
        if self.refuse:
            raise ThrottleError(name, 12.0)

    async def block(self, name: str, seconds: float) -> None:
        self.blocked.append((name, seconds))

    async def refund(self, name: str, tokens: int = 0, requests: int = 1) -> None:
        self.refunded.append((name, tokens, requests))


# ---- what is asked of the provider --------------------------------------------------------


async def test_documents_are_requested_with_the_document_task_and_768_dimensions() -> None:
    embedder = FakeEmbedder()
    await provider(embedder).embed_documents(["def a(): ...", "def b(): ..."])
    (call,) = embedder.calls
    assert call["model"] == MODEL and call["input"] == ["def a(): ...", "def b(): ..."]
    assert (call["task_type"], call["dimensions"]) == ("RETRIEVAL_DOCUMENT", 768)
    assert call["api_key"] == "gem-key"


async def test_a_query_uses_the_query_task() -> None:
    embedder = FakeEmbedder()
    vector = await provider(embedder).embed_query("where is auth handled?")
    assert embedder.calls[0]["task_type"] == "RETRIEVAL_QUERY"
    assert embedder.calls[0]["input"] == ["where is auth handled?"]
    assert len(vector) == 768


async def test_vectors_are_normalised_to_unit_length() -> None:
    (vector,) = await provider(FakeEmbedder()).embed_documents(["x"])  # Raw vector is (3, 4, 0...)
    assert math.sqrt(sum(v * v for v in vector)) == pytest.approx(1.0)
    assert vector[:2] == pytest.approx([0.6, 0.8])


def test_normalize_rejects_a_zero_vector() -> None:
    with pytest.raises(EmbeddingError):
        normalize([0.0, 0.0])


async def test_texts_are_split_into_batches_and_order_is_kept() -> None:
    embedder = FakeEmbedder()
    texts = [f"chunk {i}" for i in range(120)]
    vectors = await provider(embedder, embed_batch_size=50).embed_documents(texts)
    assert [len(c["input"]) for c in embedder.calls] == [50, 50, 20]
    assert [t for c in embedder.calls for t in c["input"]] == texts
    assert len(vectors) == 120


async def test_a_batch_is_never_larger_than_the_api_allows() -> None:
    embedder = FakeEmbedder()
    await provider(embedder, embed_batch_size=500).embed_documents(["t"] * 150)
    assert [len(c["input"]) for c in embedder.calls] == [100, 50]


async def test_no_texts_means_no_request() -> None:
    embedder = FakeEmbedder()
    assert await provider(embedder).embed_documents([]) == []
    assert embedder.calls == []


async def test_rows_returned_out_of_order_are_put_back_in_order() -> None:
    async def shuffled(**kwargs: Any) -> Any:
        vectors = [[float(i + 1)] + [0.0] * 767 for i in range(3)]
        return embedding_response(vectors, order=[2, 0, 1])

    result = await GeminiEmbeddingProvider(settings(), embedder=shuffled).embed_documents(
        ["a", "b", "c"]
    )
    assert [v[0] for v in result] == [1.0, 1.0, 1.0]  # Normalised, but still index 0, 1, 2
    assert [v.index(max(v)) for v in result] == [0, 0, 0]


async def test_blank_text_is_replaced_and_huge_text_is_cut() -> None:
    embedder = FakeEmbedder()
    await provider(embedder).embed_documents(["", "   \n", "x" * (MAX_TEXT_CHARS + 500)])
    sent = embedder.calls[0]["input"]
    assert sent[0] == "(empty)" and sent[1] == "(empty)"
    assert len(sent[2]) == MAX_TEXT_CHARS


async def test_not_configured_is_llm_unavailable() -> None:
    with pytest.raises(AppError) as caught:
        await provider(FakeEmbedder(), embed_model="").embed_query("q")
    assert caught.value.code == "llm_unavailable"


# ---- validation -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "vector",
    [
        [0.1] * 767,
        [0.1] * 769,
        [0.1] * 3072,  # What Gemini returns when it ignores the requested size
        [],
        [0.1] * 767 + [float("nan")],
        [0.1] * 767 + [float("inf")],
        [0.1] * 767 + ["0.1"],
        [0.1] * 767 + [None],
        [0.0] * 768,  # Cannot be normalised
        None,
    ],
)
async def test_a_bad_vector_is_an_error_not_a_stored_value(vector: Any) -> None:
    async def bad(**kwargs: Any) -> Any:
        return embedding_response([vector])

    with pytest.raises(EmbeddingError) as caught:
        await GeminiEmbeddingProvider(settings(), embedder=bad).embed_documents(["a"])
    assert caught.value.code == "embedding_failed"


async def test_a_short_answer_is_an_error() -> None:
    async def short(**kwargs: Any) -> Any:
        return embedding_response([[0.1] * 768])

    with pytest.raises(EmbeddingError):
        await GeminiEmbeddingProvider(settings(), embedder=short).embed_documents(["a", "b"])


# ---- quota and failures -----------------------------------------------------------------------


def test_backoff_doubles_up_to_the_cap() -> None:
    assert [backoff_delay(n, 30.0) for n in range(1, 8)] == [1, 2, 4, 8, 16, 30, 30]


async def test_a_429_is_retried_with_backoff_and_then_succeeds() -> None:
    embedder = FakeEmbedder([rate_limit_error(), rate_limit_error(), None])
    sleeper = Sleeper()
    vectors = await provider(embedder, sleeper).embed_documents(["a"])
    assert len(vectors) == 1 and len(embedder.calls) == 3
    assert sleeper.delays == [1.0, 2.0]


async def test_after_the_hard_cap_a_429_becomes_a_throttle_error_for_the_caller() -> None:
    embedder = FakeEmbedder([rate_limit_error()] * 10)
    sleeper = Sleeper()
    with pytest.raises(ThrottleError) as caught:
        await provider(
            embedder, sleeper, embed_max_attempts=4, embed_backoff_cap_seconds=3
        ).embed_documents(["a"])
    assert len(embedder.calls) == 4  # Never more than the cap, however long quota stays out
    assert sleeper.delays == [1.0, 2.0, 3.0]  # Capped, and no pause after the last try
    assert caught.value.provider == "gemini-embed" and caught.value.retry_after == 60.0


async def test_a_brief_outage_is_retried_then_reported_as_an_embedding_error() -> None:
    embedder = FakeEmbedder([unavailable_error()] * 10)
    with pytest.raises(EmbeddingError):
        await provider(embedder, embed_max_attempts=3).embed_query("q")
    assert len(embedder.calls) == 3


async def test_a_rejected_request_is_not_retried() -> None:
    embedder = FakeEmbedder([bad_request_error()])
    sleeper = Sleeper()
    with pytest.raises(EmbeddingError):
        await provider(embedder, sleeper).embed_query("q")
    assert len(embedder.calls) == 1 and sleeper.delays == []


async def test_a_bad_key_is_not_retried_and_the_message_is_user_safe() -> None:
    error = litellm.exceptions.AuthenticationError("key AIzaSECRET is bad", "gemini", MODEL)
    embedder = FakeEmbedder([error])
    with pytest.raises(EmbeddingError) as caught:
        await provider(embedder).embed_query("q")
    assert "AIza" not in caught.value.message and len(embedder.calls) == 1


async def test_the_bucket_is_checked_before_every_request_and_blocks_it() -> None:
    embedder = FakeEmbedder()
    throttle = FakeThrottle()
    gemini = GeminiEmbeddingProvider(settings(), throttle, embedder=embedder, wait=2.5)  # type: ignore[arg-type]
    await gemini.embed_documents(["abcd" * 10, "efgh" * 10])  # 20 tokens
    # 20 tokens, and two requests: each text of a batch may count against the daily quota.
    assert throttle.acquired == [("gemini-embed", 20, 2, 2.5)]

    blocked = GeminiEmbeddingProvider(
        settings(),
        FakeThrottle(refuse=True),
        embedder=embedder,  # type: ignore[arg-type]
    )
    with pytest.raises(ThrottleError) as caught:
        await blocked.embed_documents(["a"])
    assert caught.value.retry_after == 12.0
    assert len(embedder.calls) == 1  # Only the first call; the blocked one sent nothing


async def test_a_retry_does_not_charge_the_bucket_again() -> None:
    embedder = FakeEmbedder([rate_limit_error(), rate_limit_error(), None])
    throttle = FakeThrottle()
    gemini = GeminiEmbeddingProvider(settings(), throttle, embedder=embedder, sleep=Sleeper())  # type: ignore[arg-type]
    await gemini.embed_documents(["a"])
    assert len(embedder.calls) == 3
    assert len(throttle.acquired) == 1  # Charged once, however often it was retried
    assert throttle.refunded == []  # It succeeded, so nothing is given back


async def test_a_batch_that_gave_up_is_refunded_and_the_bucket_is_blocked() -> None:
    embedder = FakeEmbedder([rate_limit_error()] * 10)
    throttle = FakeThrottle()
    gemini = GeminiEmbeddingProvider(
        settings(embed_max_attempts=2),
        throttle,
        embedder=embedder,
        sleep=Sleeper(),  # type: ignore[arg-type]
    )
    with pytest.raises(ThrottleError):
        await gemini.embed_documents(["abcd" * 10])
    assert throttle.refunded == [("gemini-embed", 10, 1)]
    assert throttle.blocked == [("gemini-embed", 60.0)]


async def test_a_rejected_request_is_refunded_too() -> None:
    throttle = FakeThrottle()
    gemini = GeminiEmbeddingProvider(
        settings(),
        throttle,
        embedder=FakeEmbedder([bad_request_error()]),
        sleep=Sleeper(),  # type: ignore[arg-type]
    )
    with pytest.raises(EmbeddingError):
        await gemini.embed_query("q")
    assert len(throttle.refunded) == 1


def stated_429(headers: dict[str, str] | None = None, message: str = "quota") -> Exception:
    request = httpx.Request("POST", "https://example.test/embed")
    response = httpx.Response(429, headers=headers or {}, request=request)
    return litellm.exceptions.RateLimitError(
        message, llm_provider="gemini", model=MODEL, response=response
    )


def test_the_delay_a_429_asks_for_is_read_from_the_header_or_the_message() -> None:
    assert retry_after_of(stated_429({"Retry-After": "42"})) == 42.0
    assert retry_after_of(stated_429(message="Quota exceeded. Please retry in 34.5s.")) == 34.5
    assert retry_after_of(stated_429(message='{"retryDelay": "9s"}')) == 9.0
    assert retry_after_of(stated_429({"Retry-After": "not a number"})) is None
    assert retry_after_of(stated_429()) is None
    assert retry_after_of(ValueError("boom")) is None
    assert retry_after_of(stated_429({"Retry-After": "999999999"})) == 24 * 3600.0


async def test_a_short_stated_delay_is_slept_instead_of_the_backoff() -> None:
    embedder = FakeEmbedder([stated_429({"Retry-After": "7"}), None])
    sleeper = Sleeper()
    await provider(embedder, sleeper).embed_documents(["a"])
    assert sleeper.delays == [7.0] and len(embedder.calls) == 2


async def test_a_long_stated_delay_stops_at_once_and_blocks_everyone_else() -> None:
    embedder = FakeEmbedder([stated_429({"Retry-After": "4000"})] * 10)
    throttle = FakeThrottle()
    sleeper = Sleeper()
    gemini = GeminiEmbeddingProvider(settings(), throttle, embedder=embedder, sleep=sleeper)  # type: ignore[arg-type]
    with pytest.raises(ThrottleError) as caught:
        await gemini.embed_documents(["a"])
    assert len(embedder.calls) == 1 and sleeper.delays == []  # Nothing sent that would fail
    assert (caught.value.retry_after, caught.value.bucket) == (4000.0, "provider")
    assert throttle.blocked == [("gemini-embed", 4000.0)]
    assert len(throttle.refunded) == 1


async def test_the_inline_wait_comes_from_the_settings() -> None:
    throttle = FakeThrottle()
    gemini = GeminiEmbeddingProvider(
        settings(embed_inline_wait_seconds=41.0),
        throttle,
        embedder=FakeEmbedder(),  # type: ignore[arg-type]
    )
    await gemini.embed_documents(["a"])
    assert throttle.acquired[0][3] == 41.0


# ---- the fake and the real wire format ----------------------------------------------------------


async def test_the_fake_provider_follows_the_protocol_and_is_deterministic() -> None:
    fake: EmbeddingProvider = FakeEmbeddingProvider()
    first = await fake.embed_documents(["a", "b"])
    again = await fake.embed_documents(["a"])
    assert first[0] == again[0] and first[0] != first[1]
    assert len(first[0]) == 768
    assert await fake.embed_query("a") == first[0]


async def test_the_fake_provider_can_run_out_of_quota_and_recover() -> None:
    fake = FakeEmbeddingProvider(fail_after=3)
    await fake.embed_documents(["a", "b"])
    with pytest.raises(ThrottleError):
        await fake.embed_documents(["c", "d"])
    fake.fail_after = None
    assert len(await fake.embed_documents(["c", "d"])) == 2


@respx.mock
async def test_litellm_really_sends_the_task_type_and_dimension_gemini_expects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The one test that goes through LiteLLM itself, against a mocked HTTP endpoint."""
    # By default LiteLLM uses aiohttp, which respx cannot see. Without this the call would
    # leave the machine, so the mock being hit is part of what is checked.
    monkeypatch.setattr(litellm, "disable_aiohttp_transport", True)
    route = respx.post(
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:batchEmbedContents"
    ).mock(
        return_value=httpx.Response(
            200, json={"embeddings": [{"values": [0.5] * 768}, {"values": [0.25] * 768}]}
        )
    )
    real = GeminiEmbeddingProvider(settings())  # The default embedder is litellm.aembedding
    vectors = await real.embed_documents(["first", "second"])
    assert route.call_count == 1
    body = json.loads(route.calls[0].request.content)
    assert [r["taskType"] for r in body["requests"]] == ["RETRIEVAL_DOCUMENT"] * 2
    assert [r["outputDimensionality"] for r in body["requests"]] == [768, 768]
    assert [r["content"]["parts"][0]["text"] for r in body["requests"]] == ["first", "second"]
    assert len(vectors) == 2 and len(vectors[0]) == 768
    assert sum(v * v for v in vectors[0]) == pytest.approx(1.0)  # Normalised on our side
