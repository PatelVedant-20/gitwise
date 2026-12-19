"""A Redis token bucket per provider, so free-tier limits are respected before a call is made.

Each provider has up to three buckets: requests per minute, requests per day and tokens per
minute. A call takes from all of them in one Lua script, or from none. A bucket refills
continuously (limit / window per second) and holds at most `limit` tokens. The daily bucket is
a rolling window, which is stricter than the provider's calendar reset and so never goes over.

Callers decide what an empty bucket means: pass `wait` to sleep for up to that many seconds,
or leave it at 0 to get a `ThrottleError` carrying the retry-after.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from redis.asyncio import Redis

from app.core.config import Settings

logger = logging.getLogger("app.throttle")

GEMINI_CHAT = "gemini-chat"
GEMINI_EMBED = "gemini-embed"
GROQ = "groq"

# KEYS: one hash per bucket. ARGV: now_ms ("" = ask Redis), then (capacity, refill per ms, cost)
# per bucket. Returns {1, 0, 0} after taking, or {0, ms until every bucket has enough, the
# position (1-based) of the bucket that has to wait longest}.
_TAKE = """
local now = tonumber(ARGV[1])
if now == nil then
  local t = redis.call('TIME')
  now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
end
local state = {}
local wait = 0
local slowest = 0
for i = 1, #KEYS do
  local cap = tonumber(ARGV[2 + (i - 1) * 3])
  local rate = tonumber(ARGV[3 + (i - 1) * 3])
  local cost = tonumber(ARGV[4 + (i - 1) * 3])
  local h = redis.call('HMGET', KEYS[i], 'tokens', 'ts')
  local tokens = tonumber(h[1])
  local ts = tonumber(h[2])
  if tokens == nil then tokens = cap; ts = now end
  tokens = math.min(cap, tokens + math.max(0, now - ts) * rate)
  state[i] = tokens
  if tokens < cost then
    local need = math.ceil((cost - tokens) / rate)
    if need > wait then wait = need; slowest = i end
  end
end
if wait > 0 then
  return {0, wait, slowest}
end
for i = 1, #KEYS do
  local cost = tonumber(ARGV[4 + (i - 1) * 3])
  redis.call('HSET', KEYS[i], 'tokens', tostring(state[i] - cost), 'ts', tostring(now))
  redis.call('PEXPIRE', KEYS[i], 172800000)
end
return {1, 0, 0}
"""

# Puts a charge back after a call that did not use the provider's quota. Never above capacity.
# KEYS: one hash per bucket. ARGV: (capacity, cost) per bucket.
_GIVE_BACK = """
for i = 1, #KEYS do
  local cap = tonumber(ARGV[1 + (i - 1) * 2])
  local cost = tonumber(ARGV[2 + (i - 1) * 2])
  local tokens = tonumber(redis.call('HGET', KEYS[i], 'tokens'))
  if tokens ~= nil then
    redis.call('HSET', KEYS[i], 'tokens', tostring(math.min(cap, tokens + cost)))
  end
end
return 1
"""


class ThrottleError(Exception):
    """The provider's bucket is empty. `retry_after` is in seconds."""

    def __init__(self, provider: str, retry_after: float, bucket: str | None = None) -> None:
        super().__init__(f"{provider} is throttled for {retry_after:.1f}s")
        self.provider = provider
        self.retry_after = retry_after
        # What ran out: "rpm", "rpd" or "tpm" for our own buckets, "provider" when the provider
        # itself said to wait. None when unknown.
        self.bucket = bucket


@dataclass(frozen=True)
class ProviderLimits:
    """Per provider limits. 0 disables a bucket."""

    rpm: int = 0
    rpd: int = 0
    tpm: int = 0


def limits_from_settings(settings: Settings) -> dict[str, ProviderLimits]:
    return {
        GEMINI_CHAT: ProviderLimits(
            settings.gemini_chat_rpm, settings.gemini_chat_rpd, settings.gemini_chat_tpm
        ),
        GEMINI_EMBED: ProviderLimits(
            settings.gemini_embed_rpm, settings.gemini_embed_rpd, settings.gemini_embed_tpm
        ),
        GROQ: ProviderLimits(settings.groq_rpm, settings.groq_rpd, settings.groq_tpm),
    }


# (bucket name, window in seconds, what a call costs: requests or tokens)
_BUCKETS = (("rpm", 60), ("rpd", 86_400), ("tpm", 60))


class Throttle:
    def __init__(
        self,
        redis: Redis,
        limits: dict[str, ProviderLimits],
        *,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._redis = redis
        self._limits = limits
        # Tests pass a fake clock (seconds). Without one, Redis supplies the time.
        self._clock = clock
        self._sleep = sleep
        self._script = redis.register_script(_TAKE)
        self._give_back = redis.register_script(_GIVE_BACK)

    async def _now_ms(self) -> int:
        if self._clock is not None:
            return int(self._clock() * 1000)
        seconds, micros = await self._redis.time()
        return int(seconds) * 1000 + int(micros) // 1000

    async def block(self, provider: str, seconds: float) -> None:
        """Refuse every call to `provider` for `seconds`, because the provider told us to wait.

        Without this a second worker would send a request that is sure to be rejected.
        """
        until = await self._now_ms() + int(seconds * 1000)
        await self._redis.set(
            f"throttle:{provider}:blocked", str(until), px=int(seconds * 1000) + 1000
        )

    async def refund(self, provider: str, tokens: int = 0, requests: int = 1) -> None:
        """Give back what `acquire` took, for a call that never reached the provider's quota."""
        plan = self._plan(provider, tokens, requests)
        if not plan:
            return
        args: list[str | int | float] = []
        for _, capacity, _, cost in plan:
            args += [capacity, cost]
        await self._give_back(keys=[key for key, *_ in plan], args=args)

    def _plan(self, provider: str, tokens: int, requests: int) -> list[tuple[str, int, float, int]]:
        """(key, capacity, refill per ms, cost) for each enabled bucket of the provider."""
        limits = self._limits.get(provider)
        if limits is None:
            raise KeyError(f"unknown provider {provider!r}")
        plan: list[tuple[str, int, float, int]] = []
        for name, window in _BUCKETS:
            capacity = getattr(limits, name)
            if capacity <= 0:
                continue
            cost = max(tokens, 0) if name == "tpm" else max(requests, 1)
            if cost == 0:
                continue
            # A single call larger than the whole bucket would wait forever; cap it.
            plan.append(
                (
                    f"throttle:{provider}:{name}",
                    capacity,
                    capacity / (window * 1000),
                    min(cost, capacity),
                )
            )
        return plan

    async def try_acquire(self, provider: str, tokens: int = 0, requests: int = 1) -> float:
        """Take `requests` requests and `tokens` tokens. Returns 0, or seconds to wait."""
        wait, _ = await self._take(provider, tokens, requests)
        return wait

    async def _take(self, provider: str, tokens: int, requests: int) -> tuple[float, str | None]:
        """(0, None) after taking, or (seconds to wait, the bucket that decides how long)."""
        blocked = await self._redis.get(f"throttle:{provider}:blocked")
        if blocked is not None:
            remaining = (int(blocked) - await self._now_ms()) / 1000
            if remaining > 0:
                return remaining, "provider"
        plan = self._plan(provider, tokens, requests)
        if not plan:
            return 0.0, None
        now = "" if self._clock is None else str(int(self._clock() * 1000))
        args: list[str | int | float] = [now]
        for _, capacity, rate, cost in plan:
            args += [capacity, repr(rate), cost]
        ok, wait_ms, slowest = await self._script(keys=[key for key, *_ in plan], args=args)
        if int(ok) == 1:
            return 0.0, None
        return int(wait_ms) / 1000, plan[int(slowest) - 1][0].rsplit(":", 1)[1]

    async def acquire(
        self, provider: str, tokens: int = 0, *, requests: int = 1, wait: float = 0.0
    ) -> None:
        """Take from the provider's buckets, sleeping up to `wait` seconds in total.

        `requests` is how many request-quota units the call uses: one for a chat call, one per
        text for an embedding batch (Google may count each text of a batch as a request).

        Raises ThrottleError when the bucket would need longer than that.
        """
        waited = 0.0
        while True:
            needed, bucket = await self._take(provider, tokens, requests)
            if needed <= 0:
                return
            if waited + needed > wait:
                logger.info(
                    "throttled",
                    extra={"provider": provider, "retry_after": round(needed, 2), "bucket": bucket},
                )
                raise ThrottleError(provider, needed, bucket)
            await self._sleep(needed)
            waited += needed
