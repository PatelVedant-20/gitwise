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
