"""The evaluation harness core. Fakes only: nothing here may reach a real provider."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.core.config import get_settings
from app.services.llm import LLMClient
from app.services.throttle import ThrottleError
from evaluation.budget import (
    BudgetExceeded,
    CacheMiss,
    EvalSettings,
    Ledger,
    Plan,
    RunMeter,
    RunPaused,
)
from evaluation.cache import JsonCache, digest
from evaluation.providers import CachedCompleter, CachedEmbedder, generation_key
from tests.fake_embeddings import FakeEmbeddingProvider
from tests.fake_llm import FakeCompleter, chunk


def settings_for(tmp_path: Path, **env: str) -> EvalSettings:
    return EvalSettings.from_env({"EVAL_CACHE_DIR": str(tmp_path / "cache"), **env})


# ---- the opt-in switch and the limits --------------------------------------------------------


def test_real_calls_are_off_unless_the_switch_is_exactly_1(tmp_path: Path) -> None:
    for value in ("", "0", "true", "yes", "on", "1 ", "2"):
        assert not settings_for(tmp_path, EVAL_REAL=value).real, value
    assert settings_for(tmp_path, EVAL_REAL="1").real
    assert not EvalSettings.from_env({}).real


def test_a_step_that_needs_the_provider_refuses_to_start_without_the_switch(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="EVAL_REAL=1"):
        settings_for(tmp_path).require_real()
    settings_for(tmp_path, EVAL_REAL="1").require_real()


def test_the_limits_have_low_defaults_and_are_read_from_the_environment(tmp_path: Path) -> None:
    default = settings_for(tmp_path)
    assert (default.max_embed_texts, default.max_gen_requests) == (300, 25)
    custom = settings_for(tmp_path, EVAL_MAX_EMBED_TEXTS="40", EVAL_MAX_GEN_REQUESTS="0")
    assert (custom.max_embed_texts, custom.max_gen_requests) == (40, 0)


@pytest.mark.parametrize("value", ["abc", "-1", "1.5"])
def test_a_bad_limit_is_refused_not_ignored(tmp_path: Path, value: str) -> None:
    with pytest.raises(SystemExit):
        settings_for(tmp_path, EVAL_MAX_EMBED_TEXTS=value)


def test_the_plan_says_what_will_be_sent_and_stops_over_the_limit(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, EVAL_MAX_EMBED_TEXTS="100", EVAL_MAX_GEN_REQUESTS="10")
    fine = Plan(embed_texts=100, cached_embed_texts=50, gen_requests=10, cached_gen_requests=3)
    fine.check(settings)  # Exactly at the limit is allowed
    text = fine.describe(settings)
    assert "100 (50 already cached; limit 100)" in text and "10 (3 already cached" in text

    with pytest.raises(BudgetExceeded, match="101 embedding texts.*Nothing was sent"):
        Plan(101, 0, 1, 0).check(settings)
    with pytest.raises(BudgetExceeded, match="11 generation requests"):
        Plan(1, 0, 11, 0).check(settings)
    with pytest.raises(BudgetExceeded) as both:
        Plan(500, 0, 500, 0).check(settings)
    assert "embedding texts" in str(both.value) and "generation requests" in str(both.value)


def test_the_meter_stops_a_run_at_its_limit_even_if_the_plan_was_wrong(tmp_path: Path) -> None:
    meter = RunMeter(settings_for(tmp_path, EVAL_MAX_EMBED_TEXTS="5", EVAL_MAX_GEN_REQUESTS="2"))
    meter.take_embed(5)
    with pytest.raises(BudgetExceeded):
        meter.take_embed(1)
    meter.take_gen()
    meter.take_gen()
    with pytest.raises(BudgetExceeded):
        meter.take_gen()


def test_the_ledger_adds_up_per_utc_day_and_survives_a_bad_file(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path)
    monday, tuesday = date(2026, 12, 21), date(2026, 12, 22)
    ledger.record(embed_texts=100, today=monday)
    ledger.record(embed_texts=50, gen_requests=3, today=monday)
    ledger.record(gen_requests=1, today=tuesday)
    assert ledger.used(monday) == {"embed_texts": 150, "gen_requests": 3}
    assert ledger.used(tuesday) == {"embed_texts": 0, "gen_requests": 1}
    assert ledger.used(date(2027, 1, 1)) == {"embed_texts": 0, "gen_requests": 0}
    (tmp_path / "ledger.json").write_text("{not json", encoding="utf-8")
    assert ledger.used(monday) == {"embed_texts": 0, "gen_requests": 0}
    ledger.record(embed_texts=1, today=monday)  # Writes a fresh, valid file over the bad one
    assert json.loads((tmp_path / "ledger.json").read_text())


# ---- the cache -------------------------------------------------------------------------------


def test_the_cache_round_trips_and_treats_a_broken_file_as_a_miss(tmp_path: Path) -> None:
    cache = JsonCache(tmp_path, "things")
    key = digest({"a": 1})
    assert cache.get(key) is None and not cache.has(key)
    cache.put(key, {"x": [1.5, 2.5], "t": "héllo"})
    assert cache.get(key) == {"x": [1.5, 2.5], "t": "héllo"}
    cache._path(key).write_text('{"x": [1.5', encoding="utf-8")  # An interrupted write
    assert cache.get(key) is None


def test_the_cache_key_ignores_dict_order_but_not_content() -> None:
    assert digest({"a": 1, "b": 2}) == digest({"b": 2, "a": 1})
    assert digest({"a": 1}) != digest({"a": 2})
    assert digest(["a", "b"]) != digest(["b", "a"])


def test_namespaces_do_not_collide(tmp_path: Path) -> None:
    JsonCache(tmp_path, "one").put("ab" + "0" * 62, 1)
    assert JsonCache(tmp_path, "two").get("ab" + "0" * 62) is None


# ---- the embedder ----------------------------------------------------------------------------


def embedder(
    tmp_path: Path, inner: FakeEmbeddingProvider | None, **env: str
) -> tuple[CachedEmbedder, RunMeter, Ledger]:
    settings = settings_for(tmp_path, **env)
    meter, ledger = RunMeter(settings), Ledger(settings.cache_dir)
    return (
        CachedEmbedder(inner, JsonCache(settings.cache_dir, "embeddings"), "m", meter, ledger),
        meter,
        ledger,
    )


async def test_each_distinct_text_is_embedded_once_and_a_second_run_sends_nothing(
    tmp_path: Path,
) -> None:
    inner = FakeEmbeddingProvider()
    first, meter, ledger = embedder(tmp_path, inner)
    texts = ["alpha", "beta", "alpha", "gamma"]
    vectors = await first.embed_documents(texts)
    assert len(vectors) == 4 and vectors[0] == vectors[2]
    assert sorted(inner.documents) == ["alpha", "beta", "gamma"]  # No duplicate sent
    assert meter.embed_texts == 3 and ledger.used()["embed_texts"] == 3

    again_inner = FakeEmbeddingProvider()
    again, again_meter, _ = embedder(tmp_path, again_inner)
    assert await again.embed_documents(texts) == vectors
    assert again_inner.documents == [] and again_meter.embed_texts == 0


async def test_counts_of_cached_and_uncached_texts_feed_the_plan(tmp_path: Path) -> None:
    cached, _, _ = embedder(tmp_path, FakeEmbeddingProvider())
    await cached.embed_documents(["a", "b"])
    assert cached.cached(["a", "b", "c", "c"]) == 2
    assert cached.uncached(["a", "b", "c", "c"]) == 1  # Distinct texts, not occurrences


async def test_a_question_and_a_chunk_with_the_same_text_are_cached_separately(
    tmp_path: Path,
) -> None:
    inner = FakeEmbeddingProvider()
    cached, _, _ = embedder(tmp_path, inner)
    await cached.embed_documents(["same text"])
    await cached.embed_query("same text")
    assert inner.documents == ["same text"] and inner.queries == ["same text"]


async def test_a_different_model_does_not_reuse_vectors(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    inner = FakeEmbeddingProvider()
    for model in ("model-a", "model-b"):
        wrapper = CachedEmbedder(
            inner,
            JsonCache(settings.cache_dir, "embeddings"),
            model,
            RunMeter(settings),
            Ledger(settings.cache_dir),
        )
        await wrapper.embed_documents(["text"])
    assert inner.documents == ["text", "text"]


async def test_the_limit_stops_the_run_and_what_was_embedded_is_kept(tmp_path: Path) -> None:
    inner = FakeEmbeddingProvider()
    first, meter, _ = embedder(tmp_path, inner, EVAL_MAX_EMBED_TEXTS="120")
    texts = [f"text {i}" for i in range(200)]
    with pytest.raises(BudgetExceeded):
        await first.embed_documents(texts)
    assert meter.embed_texts == 100  # Two batches of 50 went out, a third would pass 120
    assert len(inner.documents) == 100

    resumed_inner = FakeEmbeddingProvider()
    resumed, _, _ = embedder(tmp_path, resumed_inner, EVAL_MAX_EMBED_TEXTS="120")
    await resumed.embed_documents(texts)
    assert len(resumed_inner.documents) == 100  # Only the other half


async def test_a_provider_limit_pauses_the_run_with_a_resume_time_and_keeps_progress(
    tmp_path: Path,
) -> None:
    inner = FakeEmbeddingProvider(fail_after=50, retry_after=3600.0, bucket="rpd")
    wrapper, meter, ledger = embedder(tmp_path, inner)
    texts = [f"text {i}" for i in range(120)]
    with pytest.raises(RunPaused) as paused:
        await wrapper.embed_documents(texts)
    assert paused.value.retry_after == 3600.0 and "rpd" in paused.value.reason
    assert meter.embed_texts == 50 and ledger.used()["embed_texts"] == 50  # Not counted as sent

    inner.fail_after = None  # The quota is back, a day later
    await wrapper.embed_documents(texts)
    assert len(inner.documents) == 120  # 50 earlier plus the 70 that were missing


async def test_scoring_offline_never_calls_a_provider_and_says_what_is_missing(
    tmp_path: Path,
) -> None:
    seeded, _, _ = embedder(tmp_path, FakeEmbeddingProvider())
    await seeded.embed_documents(["known"])
    offline, meter, _ = embedder(tmp_path, None)
    assert len(await offline.embed_documents(["known"])) == 1
    with pytest.raises(CacheMiss, match="1 embedding text"):
        await offline.embed_documents(["known", "unknown"])
    assert meter.embed_texts == 0


# ---- the completer ---------------------------------------------------------------------------

MODEL = "gemini/fake-pro"
ANSWER = [chunk("The check "), chunk("is in auth.py."), chunk(None, usage=(120, 8))]


def completer(
    tmp_path: Path, inner: Any | None, **env: str
) -> tuple[CachedCompleter, RunMeter, Ledger]:
    settings = settings_for(tmp_path, **env)
    meter, ledger = RunMeter(settings), Ledger(settings.cache_dir)
    return (
        CachedCompleter(inner, JsonCache(settings.cache_dir, "answers"), meter, ledger),
        meter,
        ledger,
    )


def client_over(cached: CachedCompleter) -> LLMClient:
    settings = get_settings().model_copy(update={"llm_model": MODEL, "llm_fallback": ""})
    return LLMClient(settings=settings, completer=cached)


QUESTION = [{"role": "user", "content": "Where is the password checked?"}]


async def ask(client: LLMClient) -> tuple[str, int, int]:
    stream = client.complete_stream(QUESTION)  # type: ignore[arg-type]
    text = "".join([piece async for piece in stream])
    return text, stream.usage.tokens_in, stream.usage.tokens_out


async def test_a_streamed_answer_is_stored_and_replayed_through_the_real_client(
    tmp_path: Path,
) -> None:
    inner = FakeCompleter({MODEL: ANSWER})
    first, meter, ledger = completer(tmp_path, inner)
    original = await ask(client_over(first))
    assert original == ("The check is in auth.py.", 120, 8)
    assert len(inner.calls) == 1 and meter.gen_requests == 1 and ledger.used()["gen_requests"] == 1

    never_called = FakeCompleter({MODEL: Exception("must not be called")})
    second, meter2, _ = completer(tmp_path, never_called)
    assert await ask(client_over(second)) == original
    assert never_called.calls == [] and meter2.gen_requests == 0 and second.calls == []


async def test_a_different_question_or_model_is_a_different_answer(tmp_path: Path) -> None:
    inner = FakeCompleter({MODEL: ANSWER, "groq/other": ANSWER})
    cached, _, _ = completer(tmp_path, inner)
    base = {"model": MODEL, "messages": QUESTION, "stream": True}
    assert generation_key(base) == generation_key({**base, "api_key": "x", "timeout": 5})
    assert generation_key(base) != generation_key({**base, "model": "groq/other"})
    assert generation_key(base) != generation_key(
        {**base, "messages": [{"role": "user", "content": "?"}]}
    )
    assert generation_key(base) != generation_key({**base, "stream": False})
    assert not cached.is_cached(**base)


async def test_a_non_streamed_answer_is_cached_too(tmp_path: Path) -> None:
    from tests.fake_llm import response

    inner = FakeCompleter({MODEL: response("a json reply", usage=(5, 3))})
    cached, _, _ = completer(tmp_path, inner)
    kwargs = {"model": MODEL, "messages": QUESTION, "stream": False}
    first = await cached(**kwargs)
    again = await cached(**kwargs)
    assert first.choices[0].message.content == again.choices[0].message.content == "a json reply"
    assert (again.usage.prompt_tokens, again.usage.completion_tokens) == (5, 3)
    assert len(inner.calls) == 1


async def test_the_generation_limit_stops_before_the_request_is_sent(tmp_path: Path) -> None:
    inner = FakeCompleter({MODEL: ANSWER})
    cached, meter, _ = completer(tmp_path, inner, EVAL_MAX_GEN_REQUESTS="1")
    await cached(model=MODEL, messages=QUESTION, stream=True)
    with pytest.raises(BudgetExceeded):
        await cached(model=MODEL, messages=[{"role": "user", "content": "another"}], stream=True)
    assert len(inner.calls) == 1 and meter.gen_requests == 1


async def test_a_provider_limit_pauses_the_run_and_the_request_is_not_counted(
    tmp_path: Path,
) -> None:
    class Throttled:
        async def __call__(self, **kwargs: Any) -> Any:
            raise ThrottleError("gemini", 7200.0, "rpd")

    cached, meter, ledger = completer(tmp_path, Throttled())
    with pytest.raises(RunPaused) as paused:
        await cached(model=MODEL, messages=QUESTION, stream=True)
    assert paused.value.retry_after == 7200.0
    assert meter.gen_requests == 0 and ledger.used()["gen_requests"] == 0
    assert not cached.is_cached(model=MODEL, messages=QUESTION, stream=True)


async def test_an_error_from_the_provider_is_not_cached_as_an_answer(tmp_path: Path) -> None:
    cached, _, _ = completer(tmp_path, FakeCompleter({MODEL: RuntimeError("boom")}))
    with pytest.raises(RuntimeError):
        await cached(model=MODEL, messages=QUESTION, stream=True)
    assert not cached.is_cached(model=MODEL, messages=QUESTION, stream=True)


async def test_scoring_offline_replays_answers_and_refuses_anything_new(tmp_path: Path) -> None:
    seeded, _, _ = completer(tmp_path, FakeCompleter({MODEL: ANSWER}))
    await ask(client_over(seeded))
    offline, meter, _ = completer(tmp_path, None)
    assert (await ask(client_over(offline)))[0] == "The check is in auth.py."
    with pytest.raises(CacheMiss):
        await offline(model=MODEL, messages=[{"role": "user", "content": "new"}], stream=True)
    assert meter.gen_requests == 0
