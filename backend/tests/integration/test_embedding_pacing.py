"""The embedding provider paced by the real Redis token bucket, on a fake clock.

No test sleeps and nothing reaches Gemini: the embedder is a script, the clock is a number.
"""

import pytest
import redis.asyncio as aioredis

from app.core.config import Settings
from app.services.embeddings import GeminiEmbeddingProvider
from app.services.throttle import GEMINI_EMBED, ProviderLimits, Throttle, ThrottleError
from tests.fake_embeddings import FakeEmbedder
from tests.fake_llm import rate_limit_error
from tests.integration.test_throttle import Clock


def provider(
    redis: aioredis.Redis,
    clock: Clock,
    embedder: FakeEmbedder,
    limits: ProviderLimits,
    **extra: object,
) -> GeminiEmbeddingProvider:
    settings = Settings(
        embed_model="gemini/gemini-embedding-001",
        gemini_api_key="k",  # type: ignore[arg-type]
        embed_batch_size=50,
        **extra,  # type: ignore[arg-type]
    )
    throttle = Throttle(redis, {GEMINI_EMBED: limits}, clock=clock, sleep=clock.sleep)
    return GeminiEmbeddingProvider(
        settings,
        throttle,
        embedder=embedder,
        sleep=clock.sleep,  # type: ignore[arg-type]
    )


async def test_a_large_import_is_spread_over_the_minutes_the_limit_needs(
    redis_client: aioredis.Redis,
) -> None:
    clock = Clock()
    embedder = FakeEmbedder()
    gemini = provider(redis_client, clock, embedder, ProviderLimits(rpm=100, rpd=1000, tpm=30_000))
    vectors = await gemini.embed_documents([f"chunk {i}" for i in range(250)])  # 5 batches of 50

    assert len(vectors) == 250 and len(embedder.calls) == 5
    # 100 requests are free at once, then the other 150 refill at 100 a minute: 90 seconds.
    assert sum(clock.slept) == pytest.approx(90, abs=1)
    assert max(clock.slept) <= 65  # Each wait is short enough to sleep through in the task


async def test_when_the_daily_budget_is_gone_nothing_more_is_sent(
    redis_client: aioredis.Redis,
) -> None:
    clock = Clock()
    embedder = FakeEmbedder()
    gemini = provider(redis_client, clock, embedder, ProviderLimits(rpm=1000, rpd=100, tpm=0))
    with pytest.raises(ThrottleError) as caught:
        await gemini.embed_documents([f"chunk {i}" for i in range(300)])  # 6 batches

    assert len(embedder.calls) == 2  # The two batches the daily budget could pay for
    assert caught.value.bucket == "rpd"
    assert caught.value.retry_after == pytest.approx(43_200, abs=1)  # 50 more at 100 a day
    assert clock.slept == []  # It did not sleep half a day: the job pauses instead


async def test_retries_do_not_use_up_the_daily_budget(redis_client: aioredis.Redis) -> None:
    clock = Clock()
    embedder = FakeEmbedder([rate_limit_error(), rate_limit_error(), None, None, None])
    gemini = provider(redis_client, clock, embedder, ProviderLimits(rpm=1000, rpd=100, tpm=0))
    # Two batches fit the budget of 100. If each of the two retries had charged again, the
    # second batch would already be refused.
    await gemini.embed_documents([f"chunk {i}" for i in range(100)])
    assert len(embedder.calls) == 4


async def test_a_long_retry_after_blocks_the_next_caller_without_a_request(
    redis_client: aioredis.Redis,
) -> None:
    import httpx
    import litellm

    clock = Clock()
    response = httpx.Response(
        429, headers={"Retry-After": "3600"}, request=httpx.Request("POST", "https://x.test")
    )
    told = litellm.exceptions.RateLimitError(
        "quota", llm_provider="gemini", model="m", response=response
    )
    embedder = FakeEmbedder([told])
    first = provider(redis_client, clock, embedder, ProviderLimits(rpm=1000, rpd=1000, tpm=0))
    with pytest.raises(ThrottleError) as one:
        await first.embed_documents(["a"])
    assert (one.value.bucket, one.value.retry_after) == ("provider", 3600.0)

    # A second worker asks right away: refused locally, and the provider is not contacted.
    second_embedder = FakeEmbedder()
    second = provider(
        redis_client, clock, second_embedder, ProviderLimits(rpm=1000, rpd=1000, tpm=0)
    )
    with pytest.raises(ThrottleError) as two:
        await second.embed_documents(["b"])
    assert second_embedder.calls == []
    assert two.value.bucket == "provider" and two.value.retry_after == pytest.approx(3600, abs=1)

    clock.now += 3601  # The stated time has passed
    await second.embed_documents(["b"])
    assert len(second_embedder.calls) == 1
