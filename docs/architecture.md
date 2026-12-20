# GitWise Architecture

## 1. Overview

GitWise takes a public GitHub URL and indexes the repository. It produces an AI summary, an architecture view, a file dependency graph and a risk scan. It also offers a chat whose answers cite files and line ranges, and each citation links to the code. Indexing runs as a background job and streams progress to the browser. It is built to run on free plans and runs locally; it is not hosted anywhere.

## 2. Components

```mermaid
flowchart LR
    Browser["Browser"]
    Web["Next.js (local, port 3000)"]
    API["FastAPI API (local, port 8000)"]
    Worker["Celery worker (local process)"]
    DB[("Postgres + pgvector (Docker)")]
    Redis[("Redis (Docker)")]
    Ext["External APIs: Gemini (primary), Groq (fallback), GitHub REST"]

    Browser -->|"pages, session cookie"| Web
    Browser -->|"REST / SSE"| API
    API -->|"enqueue task"| Redis
    Redis -->|"task delivery"| Worker
    Worker -->|"progress pub/sub"| Redis
    Redis -->|"progress pub/sub"| API
    API -->|"SQL"| DB
    Worker -->|"SQL"| DB
    API -->|"HTTPS"| Ext
    Worker -->|"HTTPS"| Ext
```

Everything runs on one machine: Postgres and Redis in Docker (`docker-compose.yml`), and the web app, API and worker as separate local processes. Hosting was planned and not done, so nothing here has been run on a hosted service.

## 3. How modules communicate

- **Browser to Next.js:** pages and NextAuth session cookies. The browser calls FastAPI directly, sending the session JWT in the `Authorization` header.
- **Next.js to FastAPI:** REST for commands and reads, SSE for job progress and chat tokens. Frontend types are generated from FastAPI's OpenAPI schema.
- **FastAPI to workers:** FastAPI never does slow work. It writes a job row and pushes a Celery task to Redis. The worker reports progress over Redis pub/sub, and the SSE endpoint relays it to the browser.
- **Outside world:** only `services/github.py`, `services/llm.py`, `services/embeddings.py` and `services/download.py` make network calls, so each can be mocked in tests.

## 4. API flows

### Importing a repo

1. `POST /api/v1/repos {url}` validates the URL. The host must be exactly `github.com`.
2. The API fetches repo metadata and the latest commit SHA from GitHub.
3. If `(owner, name, sha)` is already indexed, return it with `200`.
4. Otherwise insert `repositories` and `ingestion_jobs` rows, enqueue `ingest_repo(job_id)` and return `202 {job_id}`.
5. The browser opens `GET /api/v1/jobs/{id}/events` (SSE) and receives `{stage, progress}` until the job is `done` or `failed`.

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as FastAPI
    participant G as GitHub
    participant D as Postgres
    participant R as Redis
    participant W as Worker

    B->>A: POST /api/v1/repos {url}
    A->>G: metadata + latest SHA
    A->>D: lookup (owner, name, sha)
    alt already indexed
        A-->>B: 200 repo
    else new
        A->>D: insert repositories, ingestion_jobs
        A->>R: enqueue ingest_repo(job_id)
        A-->>B: 202 {job_id}
        B->>A: GET /api/v1/jobs/{id}/events
        R->>W: deliver task
        loop each stage
            W->>R: publish {stage, progress}
            R->>A: message
            A-->>B: SSE event
        end
    end
```

### Asking a question

1. `POST /api/v1/repos/{id}/chat {session_id, message}` opens an SSE response.
2. The backend embeds the question, then runs vector search and full-text search.
3. Results are fused with RRF (reciprocal rank fusion) and reranked.
4. The backend builds the prompt and streams tokens as `token` events.
5. At the end it validates citations, saves the message and sends one `citations` event with `[{path, start_line, end_line}]`.

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as FastAPI
    participant D as Postgres
    participant L as LLM

    B->>A: POST /api/v1/repos/{id}/chat
    A->>L: embed question
    A->>D: vector search + full-text search
    A->>A: RRF fusion + rerank, build prompt
    A->>L: stream completion
    loop tokens
        L-->>A: token
        A-->>B: SSE token
    end
    A->>A: validate citations
    A->>D: save message
    A-->>B: SSE citations [{path, start_line, end_line}]
```

## 5. Ingestion pipeline stages

1. **download**: fetch the repo archive at the pinned SHA.
2. **filter**: drop binaries, vendored and generated files, and oversized files.
3. **parse**: build symbol and import data with tree-sitter.
4. **graph**: derive file-level dependency edges from imports.
5. **store**: persist files, symbols, chunks and edges in Postgres.
6. **embed**: embed chunks in batches, resumable after a rate-limit stop.
7. **summarize**: generate the repo and per-module summaries with the LLM.

## 6. Free-tier constraints that shape the design

- **Rate limits are the bottleneck:** LLM and embedding calls go through a token bucket, and embedding is resumable so a 429 does not restart a job.
- **Embedding size is chosen once:** 768 dimensions. Changing it means re-embedding every chunk (ADR-0005).
- **Public repos only:** no GitHub OAuth scopes for private code, no private data to protect.
- **Groq as overflow:** requests that hit Gemini limits fall back to Groq (ADR-0004).
- **Small database:** free Postgres plans are small (about 1 GB), which is why chunk count is capped and files are filtered. This was a design target; no hosted database was used.
- **Restarts:** free hosts stop idle processes, so in-flight jobs must survive a restart (`acks_late`, resumable stages). Hosting was not done, so this was not tested on one.

## 7. Layering rules

- Routes stay thin: validate input, call a service, return a schema. No logic in route handlers.
- Workers call services and hold no logic of their own.
- Schemas are the contract. Frontend types are generated from them, never hand-written.
- No LLM or GitHub calls outside `services/github.py`, `services/llm.py`, `services/embeddings.py` and `services/download.py`.

## 8. Target folder structure

Service modules inside `services/` (`github.py`, `download.py`, `filters.py`, `parser.py`, `graph.py`, `embeddings.py`, `retrieval.py`, `rerank.py`, `llm.py`, `prompts.py`, `citations.py`) are added in later phases. The folders exist from the start.

```text
backend/
  app/
    api/            # FastAPI routers and dependencies
      routes/       # one module per resource: repos, jobs, chat
    core/           # settings, logging, security
    db/             # engine, sessions, migrations glue
    models/         # SQLAlchemy models
    schemas/        # Pydantic request/response models (the API contract)
    services/       # all business logic and every outside call
                    #   later: github, download, filters, parser, graph,
                    #   embeddings, retrieval, rerank, llm, prompts, citations
    analysis/       # risk scan and architecture analysis
    workers/        # Celery app and task entry points
  tests/
    unit/           # pure logic, no I/O
    integration/    # real Postgres and Redis
    eval/           # retrieval and citation quality checks
    fixtures/
      sample_repo/  # small repo used by tests
frontend/
  app/
    signin/         # GitHub sign-in
    repos/          # repository list and import form
      [id]/         # layout (header, tabs, live progress) and the pages below
        chat/       # cited chat
        files/      # file tree and code viewer
        graph/      # architecture and dependency graph
        analysis/   # hotspots, risks, commit history
  components/
    ui/             # buttons, fields, notices, tables, code block
    layout/         # header, footer, page container
    chat/           # composer, answers, citation chips and excerpts
    files/          # tree, viewer, copy link, explain
    graph/          # SVG graph, table, architecture view
    analysis/       # hotspots, risks, weekly chart
  lib/
    api/            # client, endpoints, errors, types generated from the OpenAPI schema
    auth/           # session, token, redirects
    sse/            # fetch-based event stream reader
    chat/           # stream hook, citation parser, answer blocks
    files/          # tree and line-range helpers, explain
    graph/          # layout (no graph library) and descriptions
    analysis/       # derived figures and polling
  tests/
    unit/           # component, hook and library tests (Vitest, jsdom)
    e2e/            # browser tests with accessibility checks (Playwright)
```

## 9. Non-goals for the MVP

- No microservices.
- No message bus beyond Redis.
- No Kubernetes.
- No private repos.
- No object storage.
