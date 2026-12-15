# ADR-0001: Use pgvector in the app Postgres, not a separate vector database
- Status: Accepted
- Date: 2026-12-16

## Context
GitWise stores chunk embeddings and needs to search them per repository and commit SHA. Free tiers matter: every extra service is another account, quota and failure point.

## Decision
Store embeddings in the same Neon Postgres as app data, using the pgvector extension with an HNSW index.

## Alternatives considered
- **Qdrant:** A second service to host, sync and secure. Filtering by repo and SHA would happen outside SQL, and deleting a repo would need a separate cleanup step.
- **Pinecone:** Hosted and external; the free plan adds another quota. Same sync and delete problems, and metadata filtering is limited to what its API offers.
- **Chroma:** Self-hosting means persistent storage we do not have on free hosting, and it is another process to run.

## Consequences
- One SQL query can filter by repo and SHA, join chunk metadata and combine vector search with full-text search.
- `ON DELETE CASCADE` from `repositories` removes chunks and vectors with no extra code.
- Neon's free tier supports pgvector.
- Vectors count against Neon's 1 GB cap.
- Revisit if the index passes roughly 150k chunks (an estimate, not a measured limit) or recall or latency become a problem.
