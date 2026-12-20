# GitWise

Paste a public GitHub repository and GitWise indexes it, then gives you an AI summary, an
architecture view, a file dependency graph, a risk scan and a chat whose answers cite exact
files and lines. Each citation links to the code it points at.

**GitWise is not hosted anywhere.** It runs on your own machine, and this page shows how. There
is no live demo. A deployment was planned and then cancelled; see [Limits](#limits-read-these).

## Features

- **Sign in with GitHub**, then add any public repository by URL. Private repositories are not
  supported.
- **Live import progress.** Indexing runs as a background job and streams its stages to the page
  over server-sent events.
- **Overview.** A summary whose facts come from the repository's manifests and whose prose comes
  from a model ([ADR-0014](docs/adr/0014-repository-summary-facts-from-manifests-prose-from-model.md)).
- **Files.** A file tree and code viewer with shareable line links, and an "Explain this file"
  action.
- **Graph.** A file dependency graph built from parsed imports (tree-sitter), and an architecture
  view whose structure comes from that graph and only whose labels come from a model
  ([ADR-0015](docs/adr/0015-architecture-overview-structure-from-graph-labels-from-model.md)).
- **Analysis.** Hotspots (size, complexity, churn), untested source files, a secrets scan and
  commit history. The metrics are computed; the model only explains them.
- **Cited chat.** Hybrid search (vector plus full text, fused with reciprocal rank fusion), an
  optional local reranker, and answers whose citations are checked against the stored files
  before they are shown. Citations the app cannot verify are dropped.
- **Free-tier aware.** Embedding is paced under the provider limits and resumes by itself after
  a quota pause, so a long import survives a rate limit.

## Architecture

```mermaid
flowchart LR
    Browser["Browser"]
    Web["Next.js 16 (port 3000)"]
    API["FastAPI API (port 8000)"]
    Worker["Celery worker"]
    DB[("Postgres 16 + pgvector")]
    Redis[("Redis 7")]
    Ext["Gemini (primary), Groq (fallback), GitHub REST"]

    Browser -->|"pages, session cookie"| Web
    Browser -->|"REST and SSE, session JWT"| API
    API -->|"enqueue task"| Redis
    Redis -->|"task delivery"| Worker
    Worker -->|"progress pub/sub"| Redis
    Redis -->|"progress pub/sub"| API
    API -->|"SQL"| DB
    Worker -->|"SQL"| DB
    API -->|"HTTPS"| Ext
    Worker -->|"HTTPS"| Ext
```

Postgres and Redis run in Docker. The API and the worker run as normal processes on your
machine, and so does the web app. The full write-up, with the import and chat sequence diagrams,
the ingestion stages and the layering rules, is in [docs/architecture.md](docs/architecture.md).
The design decisions are in 18 [architecture decision records](docs/adr/README.md).

## Stack

| Part | Choice |
|---|---|
| Web app | Next.js 16, React 19, TypeScript, Tailwind CSS 4, TanStack Query, Auth.js (GitHub) |
| API | FastAPI, SQLAlchemy 2 (async), Alembic, Pydantic settings |
| Jobs | Celery with Redis |
| Data | Postgres 16 with pgvector (HNSW index) and a generated full-text column |
| Models | Gemini and Groq through LiteLLM, `gemini-embedding-001` at 768 dimensions |
| Parsing | tree-sitter grammars, bundled |
| Reranking | Local cross-encoder, optional extra, off by default |
| Tests | pytest, Vitest, Playwright with axe accessibility checks |
| Tooling | uv (Python), pnpm (Node), Docker Compose |

## Run it locally (Windows PowerShell)

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/),
[uv](https://docs.astral.sh/uv/), Node 24 and pnpm 12. Python 3.12 is installed by uv. Open
three PowerShell windows once the setup is done; the commands below are the whole setup.

### 1. Get the code and start the databases

```powershell
git clone <this repository's URL> gitwise
cd gitwise
docker compose up -d --wait        # Postgres (host port 5433) and Redis (6379)
```

### 2. Make the keys

You need two things from outside, both free and neither needing a card:

- A **Gemini API key** from [Google AI Studio](https://aistudio.google.com/). Use a project with
  no billing account. A Groq key is optional and is used as the fallback model.
- A **GitHub OAuth app** (GitHub, Settings, Developer settings, OAuth Apps) with the callback URL
  `http://localhost:3000/api/auth/callback/github`. Its client id and secret are for sign-in.

Then make two random values. `AUTH_SECRET` signs the session token and **must be identical** in
the backend and the web app. `FERNET_KEY` encrypts stored GitHub tokens.

```powershell
node -e "console.log(require('crypto').randomBytes(32).toString('base64'))"     # AUTH_SECRET
cd backend
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"   # FERNET_KEY
cd ..
```

Copy the example files and fill the blanks. Both are git-ignored. Do not paste real keys
anywhere else.

```powershell
Copy-Item .env.example .env                              # backend: GEMINI_API_KEY, AUTH_SECRET, FERNET_KEY
Copy-Item frontend\.env.example frontend\.env.local      # web: AUTH_SECRET, AUTH_GITHUB_ID, AUTH_GITHUB_SECRET
```

`GROQ_API_KEY` and `GITHUB_TOKEN` in `.env` are optional. Without `GITHUB_TOKEN`, GitHub allows
60 requests an hour per IP, which a large import can use up.

### 3. Create the schema

```powershell
cd backend
uv sync
uv run alembic upgrade head
```

### 4. Start the three processes

Each in its own window, from the repository root.

```powershell
# Window 1: API on http://localhost:8000
cd backend; uv run uvicorn app.main:create_app --factory --reload

# Window 2: worker. Windows has no prefork pool, so use --pool=solo.
cd backend; uv run celery -A app.workers.celery_app worker -Q ingest,analysis -l info --pool=solo

# Window 3: web app on http://localhost:3000
cd frontend; pnpm install; pnpm dev
```

Open <http://localhost:3000>, sign in with GitHub and add a small public repository.
If you have `make`, `make dev`, `make api`, `make worker WORKER_POOL=solo` and `make web` do the
same thing.

**To look around without any keys for models,** run `cd backend; uv run python -m app.db.seed`
after step 3. It inserts one fake, fully indexed repository. Sign-in still needs the GitHub OAuth
app, and chat and file explanations still need a model key.

### Optional: the local reranker

```powershell
cd backend
uv sync --extra rerank       # downloads torch, and the model (about 90 MB) on first use
```

Then set `RERANK_ENABLED=true` in `.env`. It costs seconds per question on a laptop CPU (see the
results below), so it is off by default.

### Run the tests

The backend tests need the Docker services from step 1. None of the tests calls Gemini or Groq.

```powershell
cd backend; uv run pytest
cd frontend; pnpm test
cd frontend; pnpm e2e        # browser tests against a mocked API; see frontend/README.md
```

## Measured results

Everything below is copied from the two documents that hold the details, which also say how each
number was produced and what it cannot show. They are one laptop, one repository and one day, not
statements about production.

**Speed** ([docs/testing.md](docs/testing.md), measured 20 December 2026 on a Windows 11 laptop
with a fake model, so only GitWise's own work is timed):

- Time to first chat token with 20 streams open at once and the reranker off: p95 of 470 ms and
  438 ms in two runs of 100 streams. The target was under 2 s.
- With the local reranker on, the target is **not** met on this machine: one question at a time
  took 1,902 ms at the median and 2,461 ms at p95, and with 4 or more at once the model was shared
  and many questions waited out its 15 s timeout.
- Read endpoints on a repository with 395 files and 3,458 chunks (10 requests in parallel,
  p95): `/repos/{id}` 90 ms, file tree 374 ms, one file 137 ms, analysis 116 ms, summary 222 ms.
  The dependency graph took **596 ms**, over the general 500 ms threshold, and is held to its own
  1 s limit. It is rebuilt on every request, and caching it is not done.

**Answer quality** ([docs/evaluation.md](docs/evaluation.md), `kvesteri/validators`, 10 questions,
one answer model):

- Of the 7 answerable questions that are not about a test file, the expected file was among the
  chunks chosen for the prompt in 6 of 6 answered with the reranker off and 7 of 7 with it on.
  One of the 7 has no answer with the reranker off, because the network cut the request and it
  was not retried.
- Every citation in those answers exists in the pinned checkout (26 of 26 and 24 of 24). 14
  citations opened by hand all supported their claim.
- Both questions with no answer in the code were answered with "cannot be found", and neither
  invented a citation (2 of 2 in both settings).
- The reranker made no measurable difference on this test, which is too small and too easy to
  show one.

**Code checks in CI:** backend coverage must stay at or above 95 percent, and frontend coverage
at or above 90 (statements, functions, lines) and 85 (branches). These are the gates, not the
measured coverage.

## Limits (read these)

- **Not hosted.** There is no public instance. You need your own Gemini key and GitHub OAuth app,
  and a machine that can run Docker. Hosting was planned and cancelled, and nothing here has been
  run on a free host, so how it would behave there is not known. The architecture notes and some
  ADRs that mention free hosting describe what was planned, not what was measured.
- **The evaluation covers one repository.** Only `kvesteri/validators` has been run, with 10
  questions written by the author of the pipeline. `uuidjs/uuid` and `sindresorhus/conf` are
  written and frozen but have not been run, so there are no numbers for them. Do not read the
  results as rates. One question is 10 to 14 percent of any figure.
- **Citation validity is not truth.** A valid citation means the file and lines exist. It was
  checked by hand on a sample of 14 of 57, not all.
- **Not everything is embedded.** By default at most 900 chunks per repository are embedded,
  source first, and test files are not embedded ([ADR-0017](docs/adr/0017-bounded-embedding-and-vector-reuse.md)).
  The rest is found by words only.
- **Partial paths miss.** A search for `src/services` finds nothing, although `services` and
  `auth.py` alone do ([ADR-0018](docs/adr/0018-index-the-parts-of-dotted-identifiers.md)).
- **Quota pauses show UTC.** When embedding waits for provider quota, the page says when it
  resumes in UTC, not in your local time.
- **Free-tier limits apply.** Imports pause when the embedding quota runs out and continue
  by themselves, which can take many minutes for a large repository.
- **Public repositories only,** one indexed snapshot per repository
  ([ADR-0010](docs/adr/0010-one-snapshot-per-repo.md)), and a size cap (50 MB and 5,000 files by
  default).
- **The dependency graph is not cached,** and the reranker is slow on a CPU (see above).

## Design for a free tier

GitWise was built to run without paying for anything, and that shaped several choices:

- **Quota is the bottleneck, so it is managed.** Every model and embedding call goes through one
  throttle per provider, set below the free limits in `.env`. When a limit is hit anyway, the job
  pauses and resumes where it stopped, and nothing is embedded twice.
- **Fewer embeddings.** Identical chunk text reuses its vector, low-value files are skipped, and
  the per-repository chunk cap keeps one import from using a day's quota.
  See [ADR-0017](docs/adr/0017-bounded-embedding-and-vector-reuse.md).
- **One small vector size.** 768 dimensions, which keeps the index small
  ([ADR-0005](docs/adr/0005-gemini-embeddings-at-768-dimensions.md)).
- **Models only where they add something.** Facts, metrics and graph structure are computed.
  The model writes prose and labels, so a failed call degrades a sentence, not a page.
- **A fallback provider.** Requests that hit Gemini's limits can go to Groq
  ([ADR-0004](docs/adr/0004-litellm-as-only-llm-entry-point.md)).
- **Heavy parts are opt-in.** The reranker needs an extra install and is off by default.
- **No real model calls in tests or CI.** Fakes stand in, and the real evaluation is opt-in and
  budgeted.

## Adding a demo video or GIF

There is no recording in this repository yet. To add one:

1. Run the app as above and import one small repository. For a recording that needs no model
   quota, use the seeded repository (`uv run python -m app.db.seed`); chat and "Explain" will
   need a key, so skip them or record them from a real import.
2. Record about 30 to 60 seconds of the window: import progress, the overview, a file with a
   line link, the graph, and one chat answer with a citation. Windows' Snipping Tool can record
   video (Win+Shift+R), and [ScreenToGif](https://www.screentogif.com/) records GIFs directly.
3. Keep it small: crop to the app, 1280 pixels wide or less, and under about 10 MB for a GIF
   (GitHub renders GIFs inline). For a video, upload an `.mp4` by dragging it into a GitHub issue
   or release editor and use the link it gives you.
4. Save a GIF as `docs/media/demo.gif`, make sure nothing private is visible (no API keys, no
   private repositories, no personal data), and add this under the title:

   ```markdown
   ![GitWise demo](docs/media/demo.gif)
   ```

## Documentation

- [Architecture](docs/architecture.md)
- [Architecture decision records](docs/adr/README.md)
- [Testing and timing](docs/testing.md)
- [Evaluation of answer quality](docs/evaluation.md)
- [Web app notes](frontend/README.md)
