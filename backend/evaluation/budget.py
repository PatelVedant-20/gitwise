"""What a run may spend, what it has spent, and the opt-in switch for real provider calls."""

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

DEFAULT_MAX_EMBED_TEXTS = 300
DEFAULT_MAX_GEN_REQUESTS = 25
DEFAULT_CACHE_DIR = Path(__file__).resolve().parents[1] / ".eval_cache"


class BudgetExceeded(Exception):
    """The run would spend more than the limits the user set. Nothing was sent."""


class RunPaused(Exception):
    """A provider limit was reached. Everything done so far is saved; run again later."""

    def __init__(self, reason: str, retry_after: float) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


class CacheMiss(Exception):
    """Offline scoring needed something that was never fetched. Run the real step first."""


@dataclass(frozen=True)
class EvalSettings:
    real: bool
    max_embed_texts: int
    max_gen_requests: int
    cache_dir: Path

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "EvalSettings":
        env = os.environ if env is None else env
        return cls(
            real=env.get("EVAL_REAL", "") == "1",  # Only exactly "1": "true" or "yes" is off
            max_embed_texts=_count(env, "EVAL_MAX_EMBED_TEXTS", DEFAULT_MAX_EMBED_TEXTS),
            max_gen_requests=_count(env, "EVAL_MAX_GEN_REQUESTS", DEFAULT_MAX_GEN_REQUESTS),
            cache_dir=Path(env.get("EVAL_CACHE_DIR") or DEFAULT_CACHE_DIR),
        )

    def require_real(self) -> None:
        if not self.real:
            raise SystemExit(
                "This step calls a real model provider and is off by default. Set EVAL_REAL=1 "
                "to allow it (limits: EVAL_MAX_EMBED_TEXTS, EVAL_MAX_GEN_REQUESTS)."
            )


def _count(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise SystemExit(f"{name} must be a whole number, not {raw!r}.") from None
    if value < 0:
        raise SystemExit(f"{name} must not be negative.")
    return value


@dataclass(frozen=True)
class Plan:
    """What a run is about to send to a provider, after everything cached is taken out."""

    embed_texts: int
    cached_embed_texts: int
    gen_requests: int
    cached_gen_requests: int

    def describe(self, settings: EvalSettings) -> str:
        return (
            f"embedding texts to send: {self.embed_texts} "
            f"({self.cached_embed_texts} already cached; limit {settings.max_embed_texts})\n"
            f"generation requests to send: {self.gen_requests} "
            f"({self.cached_gen_requests} already cached; limit {settings.max_gen_requests})"
        )

    def check(self, settings: EvalSettings) -> None:
        problems = []
        if self.embed_texts > settings.max_embed_texts:
            problems.append(
                f"{self.embed_texts} embedding texts "
                f"(EVAL_MAX_EMBED_TEXTS={settings.max_embed_texts})"
            )
        if self.gen_requests > settings.max_gen_requests:
            problems.append(
                f"{self.gen_requests} generation requests "
                f"(EVAL_MAX_GEN_REQUESTS={settings.max_gen_requests})"
            )
        if problems:
            raise BudgetExceeded(
                "This run would send " + " and ".join(problems) + ". Nothing was sent. Raise the "
                "limit on purpose, or evaluate a smaller repository."
            )


class RunMeter:
    """Counts what this run has actually sent, and refuses to go past the limits."""

    def __init__(self, settings: EvalSettings) -> None:
        self.settings = settings
        self.embed_texts = 0
        self.gen_requests = 0

    def take_embed(self, count: int) -> None:
        if self.embed_texts + count > self.settings.max_embed_texts:
            raise BudgetExceeded(
                f"Stopped before sending {count} more embedding texts: "
                f"{self.embed_texts} sent, EVAL_MAX_EMBED_TEXTS={self.settings.max_embed_texts}."
            )
        self.embed_texts += count

    def take_gen(self) -> None:
        if self.gen_requests + 1 > self.settings.max_gen_requests:
            raise BudgetExceeded(
                f"Stopped before another generation request: {self.gen_requests} sent, "
                f"EVAL_MAX_GEN_REQUESTS={self.settings.max_gen_requests}."
            )
        self.gen_requests += 1


class Ledger:
    """What has been sent on each UTC day, kept in the cache folder.

    It is a record for the person running the evaluation, so they can see what a multi-day run
    has used. The provider's own limits are enforced by the same throttle the app uses.
    """

    def __init__(self, directory: Path) -> None:
        self._path = directory / "ledger.json"

    def _read(self) -> dict[str, dict[str, int]]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def record(
        self, *, embed_texts: int = 0, gen_requests: int = 0, today: date | None = None
    ) -> None:
        data = self._read()
        day = (today or datetime.now(UTC).date()).isoformat()
        entry = data.setdefault(day, {"embed_texts": 0, "gen_requests": 0})
        entry["embed_texts"] = entry.get("embed_texts", 0) + embed_texts
        entry["gen_requests"] = entry.get("gen_requests", 0) + gen_requests
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(self._path)

    def used(self, day: date | None = None) -> dict[str, int]:
        entry = self._read().get((day or datetime.now(UTC).date()).isoformat(), {})
        return {
            "embed_texts": entry.get("embed_texts", 0),
            "gen_requests": entry.get("gen_requests", 0),
        }
