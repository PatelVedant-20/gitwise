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
