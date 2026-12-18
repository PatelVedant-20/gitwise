# ADR-0012: Embedding is a resumable stage, and `ready` means browsable
- Status: Accepted
- Date: 2026-12-18

## Context
Embedding every chunk of a repository uses the free Gemini quota, which is small (see ADR-0005) and can run out part way through a repository, or for the rest of the day. The job must survive that without losing work, and users should not stare at a blank page while they wait.

## Decision
- **`ready` means the code is parsed and browsable**: tree, files, graph and analyses all work. The repository is marked `ready` as soon as parsing and the dependency graph are stored, before embedding starts. Chat and search quality are not part of the status.
- **The job carries the embedding state.** After `ready`, the job stays in the `embedding` stage (progress 86 to 94, by chunks embedded out of total) until every chunk has a vector, then runs the summarizing stage and ends `done`.
- **Embedding resumes, it does not restart.** The stage reads only `code_chunks WHERE embedding IS NULL`, in id order, in batches (`EMBED_BATCH_SIZE`), and commits after every batch. A crash or a quota stop loses at most one batch. A job found in `embedding` or `summarizing` with a `ready` repository skips the download and parse.
- **Running out of quota is not a failure.** The stage raises `QuotaPaused(retry_after)`. The task schedules a Celery retry after the throttle's retry-after (at least 30 seconds, at most 30 minutes, so the delay stays below the broker's one hour visibility timeout) and the job keeps `stage = embedding` with `error_code = waiting_for_quota` and a user-safe message. The message is cleared when the job resumes. Pauses have their own budget (`EMBED_MAX_PAUSES`, 96 pauses is about two days) and do not use up the three retries for transient errors. When the budget is spent the job fails with `quota_exhausted`.
- **A failure never takes the index away.** If embedding fails for another reason it is retried three times, then the job is `failed` with `embedding_failed`, but the repository stays `ready` and nothing parsed is deleted. Importing the same commit again resumes the job from `embedding`.
- **Chat before embedding is complete:** retrieval will use whatever vectors exist plus full-text search, so a half embedded repository answers with lower recall instead of refusing. The chat endpoint will say when a repository has no vectors at all.
- **If `EMBED_MODEL` is empty** (for example in local development without keys) the stage is skipped and the chunks stay NULL.

## Alternatives considered
- **Mark `ready` only when embedding is done:** simple, but a repository would be unusable for hours when the daily quota is spent.
- **A new repository status such as `searchable`:** every reader of `status` (import reuse, access rules, listing) would need to learn it. Embedding coverage is a fact about chunks, so it is read from the chunks.
- **Block in the task until quota returns:** holds a worker slot for hours and loses the job if the worker restarts.

## Consequences
- `ready` can now be set while a job is still running. Code that needs "fully indexed" must look at the job (`done`) or at embedding coverage, not at the repository status alone.
- The free quota bounds how fast a large repository becomes searchable. The throttle counts every text of an embedding batch as one request, so the daily request limit caps the chunks embedded per day (about 1,000 on the free tier, if Google counts that way).
- Reports and analyses that need the files (complexity, risk, secrets) run right after parsing, before embedding, because the files are deleted after the download stage.
