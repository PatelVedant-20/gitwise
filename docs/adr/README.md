# Architecture Decision Records

| # | Title | Status |
|---|-------|--------|
| [0001](0001-pgvector-over-separate-vector-db.md) | Use pgvector in the app Postgres, not a separate vector database | Accepted |
| [0002](0002-celery-over-fastapi-background-tasks.md) | Use Celery with Redis for ingestion jobs | Accepted |
| [0003](0003-sse-over-websockets.md) | Use SSE for job progress and chat tokens | Accepted |
| [0004](0004-litellm-as-only-llm-entry-point.md) | Route every LLM call through services/llm.py using LiteLLM | Accepted |
| [0005](0005-gemini-embeddings-at-768-dimensions.md) | Use gemini-embedding-001 at 768 dimensions | Accepted |
| [0006](0006-monorepo-with-generated-client-types.md) | One monorepo with frontend types generated from OpenAPI | Accepted |
| [0007](0007-session-jwt-claims.md) | Session JWT is a plain HS256 token with fixed claims | Accepted |
| [0008](0008-repo-visibility-and-import-reuse.md) | Who can read a repo, and what a repeat import does | Accepted |
| [0009](0009-tree-sitter-grammars-bundled.md) | Pin tree-sitter-language-pack below 1.0 so grammars are bundled | Accepted |
| [0010](0010-one-snapshot-per-repo.md) | Keep one indexed snapshot per repository | Accepted |
| [0011](0011-analysis-data-sources.md) | Where each analysis gets its data, and what a re-run can redo | Accepted |
| [0012](0012-resumable-embedding-and-repo-readiness.md) | Embedding is a resumable stage, and `ready` means browsable | Accepted |
| [0013](0013-local-cross-encoder-reranking.md) | Rerank search results with a local cross-encoder, as an opt-in extra | Accepted |
| [0014](0014-repository-summary-facts-from-manifests-prose-from-model.md) | The repository summary takes its facts from manifests and only its prose from the model | Accepted |
| [0015](0015-architecture-overview-structure-from-graph-labels-from-model.md) | The architecture overview takes its structure from the dependency graph and only its labels from a model | Accepted |
| [0016](0016-content-security-policy-without-nonces.md) | Send a fixed Content-Security-Policy, not one with per-request nonces | Accepted |
| [0017](0017-bounded-embedding-and-vector-reuse.md) | Embed a bounded, prioritised subset of chunks, and reuse vectors by content hash | Accepted |
| [0018](0018-index-the-parts-of-dotted-identifiers.md) | Index the parts of dotted identifiers and paths in the full-text column | Accepted |

New ADRs copy the template in any existing file and take the next number.
