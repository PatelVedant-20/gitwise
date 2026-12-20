# ADR-0001: Use pgvector in the app Postgres, not a separate vector database
- Status: Accepted
- Date: 2026-12-16

> **Note, 2026-12-20:** the hosting this record assumed (Neon) was never set up, and deployment
> was cancelled. GitWise runs locally, with Postgres in Docker (`docker-compose.yml`). The
> decision to keep vectors in the app's Postgres still stands; the Neon storage cap below was
> never reached or measured.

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

## Implementation notes (added with `services/retrieval.py`)
- **Filtering by repository after an HNSW scan can return too few rows.** The index returns the nearest vectors of the whole table and the `repo_id` filter is applied afterwards, so a small repository in a table full of others can get far fewer rows than asked for. This was reproduced on real pgvector with two 600 chunk repositories and one 40 chunk repository: a plain query for 30 rows with `hnsw.iterative_scan = off` returned fewer than 30.
- **Every vector search sets, with `SET LOCAL` semantics,** `hnsw.iterative_scan = relaxed_order`, `hnsw.ef_search = 100` and `hnsw.max_scan_tuples = 20000` (pgvector 0.8 or newer). Rows are re-sorted by distance afterwards, because `relaxed_order` can return neighbours slightly out of order. The settings end with the transaction. With them the small repository returns its full 30 rows, matching the exact top 30 on every query tried (recall 1.0 over six queries).
- **Safety net.** If a page still comes back short while the repository has more embedded chunks (the scan hit `max_scan_tuples`, or the server's pgvector is older than 0.8 and ignores the settings), the query is repeated as an exact scan of that repository's rows (`ORDER BY distance + 0`, which no index can serve). That is slower but always complete, and it is logged.
- **Planner note.** On a small table the planner ignores the HNSW index and answers exactly from the `repo_id` index, so the problem only appears at scale. The tests recreate that plan by dropping the `repo_id` index inside the test transaction.
- Local pgvector is 1.0.0, where `hnsw.iterative_scan` defaults to `strict_order`; older versions default to `off`. The code sets it explicitly, so it does not depend on the default. Check the version on the production database.
