# ADR-0017: Embed a bounded, prioritised subset of chunks, and reuse vectors by content hash
- Status: Accepted
- Date: 2026-12-20

## Context
Importing `pallets/click` makes 1,803 chunks. The free Gemini embedding quota is 1,000 texts a day, 100 a minute and 30,000 tokens a minute, and each text of a batch counts as a request. The import could never finish inside one day, and its job sat on "Waiting for quota" at a fixed 86% because progress only moved a few points across the whole embedding stage (ADR-0012).

The expensive part was avoidable. 815 of click's chunks are test files, which questions about how the code works rarely need. A new commit of an imported repository embedded everything again, because the older snapshot is pruned before embedding starts (ADR-0010). Retries charged the daily budget again, and a 429's stated delay was ignored.

Chunks cannot simply be left out of the database. The file viewer, explain and the analyses rebuild a file's text from its chunks.

## Decision
- **Store every chunk, embed a subset.** `code_chunks.keyword_only` marks chunks that are stored and found by full-text search but never get a vector. Chat already falls back to words when there are no vectors, so these chunks are still reachable.
- **The policy** (`services/embed_policy.py`) runs once, after parsing and before the repository becomes `ready`:
  - Test files and generated or data files are always keyword-only. Tests can be kept with `EMBED_SKIP_TESTS=false`.
  - At most `EMBED_MAX_CHUNKS` (default 900, 0 means no cap) are embedded, so a first import fits one day's quota. The order is source, then docs, then examples. Inside each group, files nearer the root come first and a file's chunks stay together.
  - The job records `chunks_total`, `chunks_keyword_only` and `chunks_capped`, and the repository page says how many chunks are searched by words only and why.
- **Reuse vectors by content hash.** Each embedded chunk stores `content_hash` (SHA-256 of the exact embedded text, which includes the path and symbol) and `embedding_model`. After parsing, and before the older snapshot is pruned, vectors are copied from any chunk with the same hash and the same model name. Anything else is embedded as before. There is no separate cache table, so storage does not grow. Chunks that predate the columns have NULL in both and are never reused. Identical texts inside one batch are sent once.
- **Pace requests under the limit.**
  - A batch takes from the Redis buckets once, however often it is retried. A batch that gives up is refunded.
  - A 429's delay is read from `Retry-After` or Gemini's message. A delay up to 30 seconds is slept. A longer one stops the batch and blocks the embedding bucket for that time, so no worker sends a request that is sure to be rejected.
  - A batch waits up to `EMBED_INLINE_WAIT_SECONDS` (65) for a free slot before the job pauses, since the per-minute limits refill within a minute. Longer waits, such as the daily limit, pause the job.
- **Say what is happening.** The paused state is unchanged (`stage = embedding`, `error_code = waiting_for_quota`, automatic resume). Its message now names the limit that ran out and when embedding resumes. The job stores `chunks_embedded` and `chunks_to_embed`, they travel in the job events, and the page shows "x of y chunks". The live stream now forwards an event at the same percentage when its notice or count changed, because the pause notice and the counts arrive at that percentage.
- **No fallback embedding model.** Vectors from different models are not comparable, so a second model would need a model per chunk and per question. That is out of scope. `embedding_model` is the column such a fallback would build on.

Measured on click: 900 chunks and about 219k tokens instead of 1,803 and 379k (-42%), which fits the daily budget and takes about 8 minutes at the free limits. A new commit about three weeks later reused about 79% of its vectors.

## Alternatives considered
- **Do not store skipped chunks:** simpler, but it breaks the file viewer, explain and the analyses.
- **A cache table keyed by hash:** reuse also survives deleting a repository, but it adds about 3 KB per vector against the 1 GB database cap. Copying from live chunks costs nothing extra.
- **Hash only the code, not the path:** more reuse when files move, at the cost of vectors that no longer carry their file's location, which questions often use.
- **A higher cap, or none:** better recall on large repositories, but it brings back the multi-day stall.
- **Fail the job when the daily budget is gone:** the code is already browsable, so a pause that resumes by itself is kinder.

## Consequences
- Questions that need test code are answered from word matches only. `EMBED_SKIP_TESTS=false` and `EMBED_MAX_CHUNKS` trade quota for coverage.
- Repositories imported before this keep every chunk embedded and carry no hash or model, so their next re-import embeds in full once.
- Moving or renaming a file changes its embedded text, so its chunks are embedded again.
- The cap's cut is a heuristic. A very large source tree loses its deepest files first.
- Generated files are recognised by path only, not by a "do not edit" header.
- The resume time is the moment the next batch fits the limit, not when the job finishes. It is shown in UTC as text from the server.
- One 429 with a long delay blocks every import that uses the embedding bucket until it ends.
- Changing the embedding model name makes every stored vector unusable for reuse, which is intended.
