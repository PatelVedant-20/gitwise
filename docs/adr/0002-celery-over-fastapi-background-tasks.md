# ADR-0002: Use Celery with Redis for ingestion jobs
- Status: Accepted
- Date: 2026-12-16

## Context
Indexing a repo takes minutes. It must retry on rate limits, survive restarts and report progress. Render's free plan has no background worker service.

## Decision
Run ingestion as Celery tasks with Redis (Upstash) as broker, with `acks_late` enabled so an interrupted task is redelivered. Progress goes over Redis pub/sub. Because Render free has no background workers, the Celery worker runs inside the API container.

## Alternatives considered
- **FastAPI BackgroundTasks:** Tasks live in the web process and die with it. There are no retries, no redelivery and no progress channel.
- **RQ:** Simpler, but weaker retry and acknowledgement controls for long, resumable jobs.
- **Arq / Dramatiq:** Viable, but smaller ecosystems. Celery is the better-known option and has the retry and ack semantics we need.

## Consequences
- Jobs survive API restarts and can be retried.
- Two processes share one container, so memory is tight on the free plan. Revisit if the worker starves the API.
- Tasks must be idempotent and resumable, since redelivery can run a stage twice.
- Moving the worker to its own service later needs no code change.
