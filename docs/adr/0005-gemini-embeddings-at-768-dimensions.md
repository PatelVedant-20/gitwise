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
