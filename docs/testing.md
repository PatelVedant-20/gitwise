# Testing

What runs where, and what is deliberately not automated. Evaluation of answer quality is in
[evaluation.md](evaluation.md) once it exists.

| Layer | Tool | Runs in CI | Calls a real model |
|---|---|---|---|
| Backend unit and integration | pytest, httpx, respx, real Postgres and Redis | yes | never (fake embedder, fake LLM) |
| Frontend unit | Vitest | yes | never |
| Browser | Playwright against a mocked API | yes | never |
| Read endpoint timing | `backend/scripts/read_timing.py` | **no**, local only | never |
| Retrieval and answer evaluation | planned, opt-in | **no** | only with `EVAL_REAL=1` |

## The two skipped tests

A normal backend run ends with `2 skipped`, and `-rs` (set in `pyproject.toml`) prints why. They
are both in `backend/tests/unit/test_rerank_real.py` and load the real cross-encoder reranker
(ADR-0013): one checks that a relevant passage outscores irrelevant ones, the other that 30
passages are scored in reasonable time. They are skipped because the model is about 90 MB, is
downloaded on first use, and is an optional extra that CI does not install. The reranker's logic
is covered with a fake scorer in `test_rerank.py`.

```powershell
cd backend
uv sync --extra rerank
$env:RUN_SLOW_TESTS = "1"; uv run pytest -m slow -rs
```

Last run on a development machine: 2 passed in 13 s. With `RUN_SLOW_TESTS=1` and the extra
missing, they fail with that instruction instead of skipping.

## Read endpoint timing

The roadmap's Phase 8 asks for k6 load tests. This project uses a small Python script instead
(`httpx` and `asyncio`, no new tool to install). It covers the read endpoints only. The chat
stream and imports are not load tested, because both need a model or GitHub, which tests must
never call.

```powershell
# Terminal 1. The read limit is 120 a minute per user and would be what gets measured.
$env:READ_RATE_LIMIT = "100000"; make api
# Terminal 2. Use a repository that is indexed, and a GitHub id that may read it.
cd backend
uv run python -m scripts.read_timing --repo-id 9 --github-id 195135759
```

- It sends only GET requests, and refuses any host but this machine unless `--allow-remote`.
- It signs a session token with `AUTH_SECRET` the way the web app does, and never prints it.
- It stops with a hint if the server answers 429, so the limiter is never timed by mistake.
- It exits 1 if a request failed or an endpoint's p95 is over `--budget-p95-ms` (default 500, an
  arbitrary sanity threshold chosen here, not a requirement from the roadmap).
- The largest file of the repository is the one fetched, as the worst case for `/files`.

### Measured, 20 December 2026

One laptop (Windows 11), one `uvicorn` process, Postgres and Redis in Docker, 200 requests per
endpoint after 10 warm-up requests. Repository 9 has 395 files and 3,458 chunks. These are
sanity numbers on a development machine, not a statement about production.

| Endpoint (repo 9) | p50 | p95 at 10 in parallel | p95, one at a time |
|---|---|---|---|
| `/health` | 9 ms | 26 ms | 1.8 ms |
| `/repos/{id}` | 53 ms | 90 ms | |
| `/repos/{id}/tree` (74 KB) | 88 ms | 374 ms | 22 ms |
| `/repos/{id}/files` (largest) | 80 ms | 137 ms | |
| `/repos/{id}/graph` | 167 ms | **596 ms** | 29 ms |
| `/repos/{id}/analysis` (46 KB) | 78 ms | 116 ms | 21 ms |
| `/repos/{id}/summary` | 60 ms | 222 ms | |

- Every request succeeded (no errors, no 429).
- **`/graph` on the largest repository went over the 500 ms threshold at 10 in parallel in both
  runs** (571 and 596 ms). One at a time it takes about 23 ms at the median, so the cost is
  queueing on a single process, not a slow query. Its first request after start took about
  410 ms. Nothing was changed in response; it is recorded here as a known limit.
- The roadmap's other target, p95 time to first chat token under 2 s with a fake LLM, is **not
  measured**: the chat stream is not covered by this script.
