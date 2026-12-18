# ADR-0005: Use gemini-embedding-001 at 768 dimensions
- Status: Accepted
- Date: 2026-12-16

## Context
Embeddings are stored in pgvector and indexed with HNSW. `gemini-embedding-001` returns 3072 dimensions by default, and supports smaller output sizes.

## Decision
Request 768 dimensions. Use task type `RETRIEVAL_DOCUMENT` for chunks and `RETRIEVAL_QUERY` for questions. The dimension is fixed in the schema (`vector(768)`) and treated as permanent. Truncated vectors may need L2 normalisation; confirm against current Gemini docs when implementing.

## Alternatives considered
- **3072 dims with halfvec:** Works, but doubles storage per vector against a 1 GB database and adds a type difference to every query.
- **Local sentence-transformers:** Needs model weights and CPU or RAM we do not have on free hosting.
- **OpenAI embeddings:** Paid, which breaks the free-plan constraint.

## Consequences
- 3072 dimensions exceed the 2000-dimension limit for HNSW on pgvector's `vector` type, so the default cannot be indexed.
- 768 dimensions use a quarter of the storage of 3072.
- Changing dimension or model later means re-embedding every chunk.
- Mixing task types incorrectly degrades retrieval, so both are set in `services/embeddings.py` only.

## Implementation notes (added with `services/embeddings.py`)
- **LiteLLM can do both.** For `gemini/gemini-embedding-001`, `task_type` is sent as Gemini's `taskType` and `dimensions` as `outputDimensionality`, in one `batchEmbedContents` request. A test captures the real request body to prove it, so no workaround is needed and the plan is unchanged.
- **Normalisation is ours.** Reduced-size vectors are not unit length, so every vector is L2-normalised before it is returned. Every vector must also be exactly 768 finite numbers, or `EmbeddingError` is raised and nothing is stored.
- **Quota.** A token bucket (`gemini-embed`) is checked before each request. If Gemini still answers 429, a batch is retried with backoff (1, 2, 4 ... seconds, capped, at most `EMBED_MAX_ATTEMPTS` tries) and then surfaces as `ThrottleError`, which means "pause and resume later", not "fail".
- **Tests cannot use respx for LiteLLM by default**: it sends requests through aiohttp, which respx does not see, so an unmocked call would reach the real API. Tests that go through LiteLLM itself set `litellm.disable_aiohttp_transport = True` so respx can intercept; all other tests inject a fake embedder.
- The `dimensions` and `task_type` parameters are Gemini specific. Switching `EMBED_MODEL` to another provider needs a code change here, not only an env var.
