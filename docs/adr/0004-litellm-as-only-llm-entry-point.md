# ADR-0004: Route every LLM call through services/llm.py using LiteLLM
- Status: Accepted
- Date: 2026-12-16

## Context
GitWise uses Gemini Flash as the primary model and needs Groq as overflow when Gemini rate-limits. Free-tier limits make fallback a core requirement.

## Decision
All LLM calls go through `services/llm.py`, which wraps LiteLLM. Gemini Flash is primary. On a 429, it retries on Groq. Calls are traced in Langfuse. Model names come from environment variables, never from code.

## Alternatives considered
- **Google SDK directly:** Locks the code to one provider and forces us to write fallback and tracing ourselves.
- **LangChain:** A large abstraction layer for what is one function: completion with fallback. It adds dependencies and hides request details we want to trace.

## Consequences
- One place to mock, trace, rate-limit and swap models.
- Changing a model is an env var change.
- LiteLLM becomes a dependency whose provider mappings we must keep current.
- Fallback models may answer differently; prompts must work on both.

## Implementation notes (added with `services/llm.py`)
- **The fallback loop is ours, not LiteLLM's.** `acompletion` is called with `num_retries=0` and we try `LLM_MODEL`, then `LLM_FALLBACK`. Retrying a 429 on the same model only spends quota, and an explicit loop lets us take a free-tier slot from the right provider bucket (`services/throttle.py`) before each attempt and report which model answered.
- **A stream can switch models only before its first token.** After text has reached the caller, a failure ends the stream with `llm_unavailable`, so two answers are never glued together.
- **`complete_stream()` returns an `LLMStream`** (an async iterator of text deltas) instead of a bare async generator, so that `model`, `usage` and `fell_back` can be read after it ends and `aclose()` can cancel the upstream request when a client disconnects.
- **Throttle first, then call.** Each provider has requests per minute, requests per day and tokens per minute buckets in Redis, taken together or not at all. The token cost of a call is estimated as prompt characters / 4 plus `LLM_MAX_OUTPUT_TOKENS`. A throttled primary moves on to the fallback like a 429 does.
- **Langfuse is optional.** Tracing turns on only when both `LANGFUSE_*` keys are set and the `langfuse` package is installed; otherwise it is skipped (with a warning when keys are set without the package). The package is not a dependency of the backend.
- **Errors:** `llm_rate_limited` (429, with `Retry-After`) when every model is limited, `llm_unavailable` (503) for anything else. Provider error text is logged by type only and never sent to users.
