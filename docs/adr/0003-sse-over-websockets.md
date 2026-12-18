# ADR-0003: Use SSE for job progress and chat tokens
- Status: Accepted
- Date: 2026-12-16

## Context
The browser needs server push for two things: ingestion progress and streamed chat tokens. Both are one-way, server to client.

## Decision
Use Server-Sent Events. Job progress uses `GET /api/v1/jobs/{id}/events` with `EventSource`. Chat needs a POST body, so the browser uses `fetch` with a stream reader. The server sends periodic heartbeat comments and sets `X-Accel-Buffering: no` so proxies do not buffer the stream.

## Alternatives considered
- **WebSockets:** Two-way is not needed. They need their own auth handshake and more proxy and hosting care for no gain here.
- **Polling:** Adds latency and requests, and cannot stream tokens smoothly.

## Consequences
- Plain HTTP, so the same JWT header and CORS rules apply.
- Native `EventSource` cannot send POST or headers, so chat uses a custom `fetch` reader.
- Reconnect and heartbeat handling are our responsibility.
- Idle-connection limits on the free hosts are not verified; heartbeats are the mitigation.
- **Amended 2026-12-18:** the API accepts the session JWT only in the `Authorization` header (ADR-0007), and native `EventSource` cannot send headers. So job progress, like chat, is read with a fetch-based reader (for example `@microsoft/fetch-event-source`), not `EventSource`. A token in the query string is rejected because it would end up in logs.
- **Amended 2026-12-19 (chat):** `POST /api/v1/repos/{id}/chat` answers with `token` events, then `citations` and `done`, or `error` at any point, each with a JSON payload typed in `schemas/chat.py` (published in the OpenAPI components). Request problems (unknown repo or conversation, repo not indexed, rate limit) are ordinary HTTP errors sent before the stream starts. Once streaming has begun the status is already 200, so a model failure becomes an `error` event carrying the same `code` as the standard error body. The user's message is saved when the request is accepted; the answer is saved only when it completes, so a failed or abandoned answer leaves no partial message. When the client disconnects the model request is cancelled.
