# ADR-0011: Where each analysis gets its data, and what a re-run can redo
- Status: Accepted
- Date: 2026-12-18

## Context
Phase 5 adds four analyses (commit insights, complexity, hotspots, risk). Their inputs live in different places: the repository files exist only in a temp folder during ingestion, GitHub's history costs one request per commit, and the registries are third-party services. A free GitHub token allows 5,000 requests an hour, an anonymous one only 60.

## Decision
- **Stored kinds.** `commit_insights`, `complexity` and `hotspots` use the existing enum values. Dependencies, untested folders and secrets are one `risk` report, because they answer one question ("what should I worry about"). The brief wrote `kind="commits"`; the enum value `commit_insights` is used instead of adding a migration for a name.
- **Commit history is sampled.** The weekly counts need only the commit list (100 commits per request). Contributors per folder and per-file churn need each commit's changed files, one request each, so only the newest `COMMIT_DETAIL_LIMIT` (100) non-merge commits are read. The findings carry `sampled_commits` and `partial`, so the UI can say "based on the last 100 commits". Merges are skipped because they repeat their parents' changes. A rate limit part-way keeps what was read.
- **Conditional requests.** Every history request sends `If-None-Match` when the ETag is cached in Redis. A `304` does not count against the rate limit.
- **Complexity is measured during parsing**, while the file text is in memory, and stored on `file_nodes.complexity`. The report is a query over those columns, so it can be rebuilt without downloading anything.
- **Hotspots need no network.** They combine the stored commit insights (churn) with stored complexity, and write churn to `file_nodes.churn`. If history was never analysed the report says `churn_available: false` instead of guessing.
- **Secrets are scanned only during ingestion**, the one time the files are on disk. Manifests are collected at the same time. A finding holds path, line and type, and the class has no field for the value, so it cannot reach the database, the API or the logs.
- **Registry lookups happen after the temp folder is deleted**, with a 30 second budget, a cache (Redis, 6 hours), a circuit breaker and a cap of 200 packages. Only pinned requirements are looked up: `>=1.0` allows the latest version, so it cannot be behind. "More than one major version behind" means a gap of two or more.
- **Package names are untrusted.** They come from the repository's manifests, so they are matched against the registries' own naming rules (`fullmatch`) before they are put in a URL, and redirects are not followed.
- **Best effort.** A failure in the complexity or risk step is logged and skipped. It never turns a good index into a failed job.
- **What a re-run can redo** (`POST /repos/{id}/analysis`, commit 41): commit insights, hotspots, the complexity report and the dependency check. It cannot redo secret scanning or complexity measurement, which need the files; those keep their stored values.

## File content, graph and re-runs (added with the repo data endpoints)
- **`GET /repos/{id}/files` rebuilds the file from the database.** Repository files are deleted after indexing and a GitHub contents call would spend the rate limit on every click, so the text comes from `code_chunks`. Chunks are not a lossless copy, though: the chunker drops blank lines and runs of lone brackets (a class's closing `}`) on purpose, because they would only add noise to search. Ingestion therefore stores those lines in `file_nodes.uncovered` (`[[line, text], ...]`, null when a file is fully covered). Chunks plus these lines give back every line; a whitespace-only line is returned empty and the final newline is not included. A test rebuilds every sample file and compares it with the original.
- **Paths are checked, not trusted.** The file is looked up by exact path and never opened on disk, so `../` could not escape. It is rejected with `invalid_path` anyway (empty segments, `.`/`..`, backslashes, drive letters, control characters, more than 1,024 characters), so that stays true if the lookup ever changes. Output is cut at 300,000 characters on a line boundary.
- **The tree is nested but bounded.** Folders deeper than 32 levels are folded into one name, so a hostile repository cannot make the response too deep to serialise.
- **The graph is folder-level by default.** `depth` sets how many folder levels make one node, `expand` shows chosen folders as single files, `external` adds the 30 most-used packages. Imports are counted into the node each end belongs to; an edge is marked `mutual` when the opposite edge exists, which is how import cycles show. At most 500 nodes are returned, largest first, with `truncated` set.
- **Reads share one rate limit** of 120 a minute per user (`READ_RATE_LIMIT`). Re-runs are limited to 5 an hour (`ANALYSIS_RATE_LIMIT`) because each one calls GitHub.
- **A re-run needs the repo to be in the user's list**, not only readable. Reading a public repo someone else indexed is open to everyone; making the server call GitHub is not. Anyone else gets 404, as everywhere else.
- **Analysis runs by itself after a successful index.** The ingest task schedules one `analyze_repo` run on the `analysis` queue, so commit insights and hotspots appear without a click. If queueing fails the index is still done.
- **Two Redis keys per run.** `analysis:lock:{repo}` is set with NX and is the only thing that stops two runs; it expires after 15 minutes if a worker dies. `analysis:run:{repo}` holds the latest state (`running`, `done`, `partial`, `failed`, with an error code) for 24 hours. They are separate so a finished run, whose result stays visible, never blocks the next one.
- **Steps are independent.** A run recomputes commit insights, hotspots, the complexity report and the dependency check; one failing (for example GitHub rate limiting) gives `partial` and the rest still update. The task is not retried: the user can run it again.

## Alternatives considered
- **Fetch file content from GitHub on demand:** exact bytes, but one API call per view against a 60 an hour anonymous limit, plus a cache to build and keep consistent.
- **Store every file's full text:** simplest to read back, but it roughly doubles the text stored in a database capped at 1 GB.
- **Emit bracket-only chunks so chunks alone are complete:** would add chunks that are embedded and returned by search for no benefit.
- **Read every commit's files:** exact, but a 2,000-commit repo would need 2,000 requests, more than an anonymous quota and slow with a token.
- **Clone the repository for `git log`:** gives full history for free, but needs a git binary, much more disk and bandwidth, and a second download path outside `services/download.py`.
- **Re-download the snapshot for each re-run:** simpler to reason about, but costs a full download to refresh numbers that rarely change.
- **A separate table for secrets:** would allow a different retention, at the cost of a migration for data that is only ever shown with the rest of the risk report.

## Consequences
- Churn and contributor numbers are for the recent past, not the full history. Old, stable hotspots will rank lower than they deserve in a very busy repo.
- A secret that is added after ingestion is not found until the repo is re-indexed at a new commit.
- Secret detection is pattern based. It finds well-known token formats and literal `password = "..."` assignments, and misses anything else; it is a screen, not a replacement for a dedicated scanner.
- The untested-folder check matches file names (`test_service.py` for `service.py`). It cannot tell which of two `service.py` files a test covers, and it says nothing about coverage.
