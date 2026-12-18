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

## Alternatives considered
- **Read every commit's files:** exact, but a 2,000-commit repo would need 2,000 requests, more than an anonymous quota and slow with a token.
- **Clone the repository for `git log`:** gives full history for free, but needs a git binary, much more disk and bandwidth, and a second download path outside `services/download.py`.
- **Re-download the snapshot for each re-run:** simpler to reason about, but costs a full download to refresh numbers that rarely change.
- **A separate table for secrets:** would allow a different retention, at the cost of a migration for data that is only ever shown with the rest of the risk report.

## Consequences
- Churn and contributor numbers are for the recent past, not the full history. Old, stable hotspots will rank lower than they deserve in a very busy repo.
- A secret that is added after ingestion is not found until the repo is re-indexed at a new commit.
- Secret detection is pattern based. It finds well-known token formats and literal `password = "..."` assignments, and misses anything else; it is a screen, not a replacement for a dedicated scanner.
- The untested-folder check matches file names (`test_service.py` for `service.py`). It cannot tell which of two `service.py` files a test covers, and it says nothing about coverage.
