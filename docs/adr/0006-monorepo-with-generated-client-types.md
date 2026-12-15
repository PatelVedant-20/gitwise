# ADR-0006: One monorepo with frontend types generated from OpenAPI
- Status: Accepted
- Date: 2026-12-16

## Context
Backend and frontend share one API contract and are built by one person. Hand-maintained duplicate types drift.

## Decision
Keep backend and frontend in one repository. FastAPI's OpenAPI schema is the contract. `openapi-typescript` generates the frontend types into `frontend/lib/api`, and CI fails if the generated file differs from what is committed.

## Alternatives considered
- **Two repositories:** Needs cross-repo version coordination and separate CI for every contract change.
- **Hand-written types:** Silent drift between server and client; errors appear at runtime instead of in CI.

## Consequences
- One PR can change an endpoint and its callers.
- CI needs a generate-and-diff step.
- Contributors must regenerate types after changing schemas.
- Backend and frontend share one release history.
