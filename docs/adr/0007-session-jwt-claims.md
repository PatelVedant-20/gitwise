# ADR-0007: Session JWT is a plain HS256 token with fixed claims
- Status: Accepted
- Date: 2026-12-18

## Context
NextAuth issues the session and the browser calls FastAPI directly with `Authorization: Bearer`. The backend never runs a login flow, so it only needs to verify a token. NextAuth encrypts its session JWT (a JWE) by default, which the backend cannot read without NextAuth's key derivation.

## Decision
The frontend signs a plain HS256 JWT with `AUTH_SECRET` (NextAuth's `jwt.encode` and `jwt.decode` are overridden in Phase 7). Claims:

- `sub`: the GitHub user id, as a string (JWT subjects are strings).
- `login`: the GitHub login.
- `avatar_url`: optional avatar URL.
- `exp`: required. `iat` is optional.

The backend accepts only HS256, requires `exp`, `sub` and `login`, and rejects every token when `AUTH_SECRET` is empty. The `users` row is created on the first valid request and its login and avatar are refreshed on later ones.

## Alternatives considered
- **Decrypt NextAuth's default JWE in Python:** ties the backend to NextAuth internals that change between versions.
- **Backend-issued sessions or an OAuth flow in FastAPI:** a second login path to build and secure, against the rule that the backend never logs anyone in.
- **RS256 with a public key:** better key separation, but one more secret pair to manage for a single-frontend app.

## Consequences
- Anyone holding `AUTH_SECRET` can mint a token for any user, so it must stay server-side in the frontend (never `NEXT_PUBLIC_`).
- Rotating the secret signs every user out.
- Tokens cannot be revoked before `exp`; keep the lifetime short.
- Phase 7 must implement the matching `jwt.encode` override.
