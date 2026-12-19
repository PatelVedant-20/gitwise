"""The Redis token bucket, on a real Redis with a fake clock so no test sleeps."""

import pytest
import redis.asyncio as aioredis

from app.services.throttle import ProviderLimits, Throttle, ThrottleError


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def make(redis: aioredis.Redis, clock: Clock, **limits: ProviderLimits) -> Throttle:
    return Throttle(redis, limits or {"p": ProviderLimits(rpm=60)}, clock=clock, sleep=clock.sleep)


async def test_requests_are_allowed_up_to_the_limit_then_refused(
    redis_client: aioredis.Redis,
) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpm=3))
    for _ in range(3):
        await throttle.acquire("p")
    with pytest.raises(ThrottleError) as caught:
        await throttle.acquire("p")
    assert caught.value.provider == "p"
    assert caught.value.retry_after == pytest.approx(20.0, abs=0.01)  # 3 per minute: 1 per 20 s


async def test_the_bucket_refills_with_time(redis_client: aioredis.Redis) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpm=3))
    for _ in range(3):
        await throttle.acquire("p")
    clock.now += 19
    with pytest.raises(ThrottleError):
        await throttle.acquire("p")
    clock.now += 1.1
    await throttle.acquire("p")  # One token is back
    with pytest.raises(ThrottleError):
        await throttle.acquire("p")


async def test_a_waiting_caller_sleeps_until_a_slot_frees_up_and_then_goes(
    redis_client: aioredis.Redis,
) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpm=3))
    for _ in range(3):
        await throttle.acquire("p")
    await throttle.acquire("p", wait=30)
    assert len(clock.slept) == 1 and clock.slept[0] == pytest.approx(20.0, abs=0.01)


async def test_a_caller_that_would_wait_too_long_gets_the_retry_after_instead(
    redis_client: aioredis.Redis,
) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpm=3))
    for _ in range(3):
        await throttle.acquire("p")
    with pytest.raises(ThrottleError) as caught:
        await throttle.acquire("p", wait=5)
    assert caught.value.retry_after == pytest.approx(20.0, abs=0.01)
    assert clock.slept == []  # It did not sleep: the wait would not have been enough


async def test_the_daily_bucket_limits_even_when_the_minute_bucket_has_room(
    redis_client: aioredis.Redis,
) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpm=100, rpd=2))
    await throttle.acquire("p")
    await throttle.acquire("p")
    with pytest.raises(ThrottleError) as caught:
        await throttle.acquire("p")
    assert caught.value.retry_after == pytest.approx(43_200, abs=1)  # 2 a day: one per 12 hours


async def test_tokens_per_minute_are_a_separate_bucket(redis_client: aioredis.Redis) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpm=100, tpm=1000))
    await throttle.acquire("p", tokens=700)
    with pytest.raises(ThrottleError) as caught:
        await throttle.acquire("p", tokens=700)
    assert caught.value.retry_after == pytest.approx(24.0, abs=0.1)  # 400 short at 1000/60s
    await throttle.acquire("p", tokens=300)  # A smaller call still fits


async def test_a_refused_call_takes_nothing_from_any_bucket(redis_client: aioredis.Redis) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpm=2, tpm=100))
    await throttle.acquire("p", tokens=100)  # Uses 1 of 2 requests and all 100 tokens
    with pytest.raises(ThrottleError):
        await throttle.acquire("p", tokens=100)  # Tokens are out, although a request is left
    clock.now += 60  # Everything refills; the refused call must not have charged a request
    await throttle.acquire("p", tokens=0)
    await throttle.acquire("p", tokens=0)
    with pytest.raises(ThrottleError):
        await throttle.acquire("p", tokens=0)


async def test_requests_are_charged_only_for_calls_that_were_let_through(
    redis_client: aioredis.Redis,
) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpm=2, tpm=100))
    await throttle.acquire("p", tokens=100)
    with pytest.raises(ThrottleError):
        await throttle.acquire("p", tokens=100)
    # One request was spent, so exactly one is left; the refused call was not charged.
    await throttle.acquire("p", tokens=0)
    with pytest.raises(ThrottleError):
        await throttle.acquire("p", tokens=0)


async def test_a_call_bigger_than_the_whole_bucket_is_capped_not_stuck(
    redis_client: aioredis.Redis,
) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(tpm=500))
    await throttle.acquire("p", tokens=9_999)  # Takes the full 500, does not wait forever
    with pytest.raises(ThrottleError):
        await throttle.acquire("p", tokens=1)


async def test_providers_do_not_share_buckets(redis_client: aioredis.Redis) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, a=ProviderLimits(rpm=1), b=ProviderLimits(rpm=1))
    await throttle.acquire("a")
    await throttle.acquire("b")
    with pytest.raises(ThrottleError):
        await throttle.acquire("a")


async def test_zero_means_unlimited_and_unknown_providers_are_a_bug(
    redis_client: aioredis.Redis,
) -> None:
    throttle = make(redis_client, Clock(), p=ProviderLimits())
    for _ in range(50):
        await throttle.acquire("p", tokens=10_000)
    with pytest.raises(KeyError):
        await throttle.acquire("nope")


async def test_the_real_redis_clock_is_used_when_no_clock_is_given(
    redis_client: aioredis.Redis,
) -> None:
    throttle = Throttle(redis_client, {"p": ProviderLimits(rpm=1)})
    await throttle.acquire("p")
    with pytest.raises(ThrottleError) as caught:
        await throttle.acquire("p")
    assert 50 < caught.value.retry_after <= 60


async def test_a_failed_wait_budget_can_be_retried_later_and_succeeds(
    redis_client: aioredis.Redis,
) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpm=1))
    await throttle.acquire("p")
    with pytest.raises(ThrottleError) as caught:
        await throttle.acquire("p")
    clock.now += caught.value.retry_after + 0.01
    await throttle.acquire("p")


async def test_a_call_can_cost_several_requests(redis_client: aioredis.Redis) -> None:
    """An embedding batch of N texts is charged N requests."""
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpm=10, rpd=15))
    await throttle.acquire("p", requests=6)
    with pytest.raises(ThrottleError) as caught:
        await throttle.acquire("p", requests=6)  # 4 minute-requests are left, and 9 daily ones
    assert caught.value.retry_after == pytest.approx(12.0, abs=0.1)  # 2 more at 10 per minute
    await throttle.acquire("p", requests=4)
    with pytest.raises(ThrottleError):
        await throttle.acquire("p")


# ---- which bucket decides, blocking, and giving a charge back ---------------------------------


async def test_the_refused_call_says_which_bucket_decides(redis_client: aioredis.Redis) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpm=100, rpd=100, tpm=100_000))
    await throttle.acquire("p", requests=100)  # Empties both request buckets
    with pytest.raises(ThrottleError) as caught:
        await throttle.acquire("p", requests=50)
    # The minute bucket needs 30 s to hold 50 again; the daily bucket needs 12 hours.
    assert caught.value.bucket == "rpd"
    assert caught.value.retry_after == pytest.approx(43_200, abs=1)

    clock.now += 86_400  # A day later everything is full again
    await throttle.acquire("p", requests=100)
    clock.now += 31  # Only the minute bucket is short
    with pytest.raises(ThrottleError) as minute:
        await throttle.acquire("p", requests=100)
    assert minute.value.bucket in ("rpm", "rpd")


async def test_only_the_minute_bucket_decides_for_a_burst(redis_client: aioredis.Redis) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpm=10, rpd=1000, tpm=1000))
    await throttle.acquire("p", tokens=1000)
    with pytest.raises(ThrottleError) as caught:
        await throttle.acquire("p", tokens=500)
    assert caught.value.bucket == "tpm" and caught.value.retry_after == pytest.approx(30, abs=0.1)


async def test_a_refund_gives_the_charge_back_and_never_overfills(
    redis_client: aioredis.Redis,
) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpd=10, tpm=100))
    await throttle.acquire("p", tokens=60, requests=4)
    await throttle.refund("p", tokens=60, requests=4)
    await throttle.acquire("p", tokens=100, requests=10)  # Everything is available again
    await throttle.refund("p", tokens=100, requests=10)
    await throttle.refund("p", tokens=100, requests=10)  # A second refund cannot overfill
    await throttle.acquire("p", tokens=100, requests=10)
    with pytest.raises(ThrottleError):
        await throttle.acquire("p", tokens=1, requests=1)


async def test_a_refund_before_anything_was_taken_is_harmless(
    redis_client: aioredis.Redis,
) -> None:
    throttle = make(redis_client, Clock(), p=ProviderLimits(rpd=10))
    await throttle.refund("p", requests=3)
    await throttle.acquire("p", requests=10)


async def test_a_blocked_provider_refuses_every_call_until_the_time_is_up(
    redis_client: aioredis.Redis,
) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, p=ProviderLimits(rpm=1000))
    await throttle.block("p", 90)
    with pytest.raises(ThrottleError) as caught:
        await throttle.acquire("p")
    assert caught.value.bucket == "provider"
    assert caught.value.retry_after == pytest.approx(90, abs=0.01)
    clock.now += 45
    with pytest.raises(ThrottleError) as half:
        await throttle.acquire("p")
    assert half.value.retry_after == pytest.approx(45, abs=0.01)
    clock.now += 46
    await throttle.acquire("p")  # The block has ended


async def test_a_block_on_one_provider_leaves_the_others_alone(
    redis_client: aioredis.Redis,
) -> None:
    clock = Clock()
    throttle = make(redis_client, clock, a=ProviderLimits(rpm=10), b=ProviderLimits(rpm=10))
    await throttle.block("a", 60)
    await throttle.acquire("b")
