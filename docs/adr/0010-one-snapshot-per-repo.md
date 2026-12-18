# ADR-0010: Keep one indexed snapshot per repository
- Status: Accepted
- Date: 2026-12-18

## Context
Every new commit of a repo is a new `repositories` row with its own files, chunks and edges (ADR-0008). Keeping them all would exhaust the 1 GB database cap quickly, and the app only ever imports the latest commit.

## Decision
- When a snapshot finishes (`ready`), the other `ready` or `failed` snapshots of the same `(owner, name)` are deleted. Rows that are `queued` or `indexing` are never touched, because a worker is using them.
- Before deleting, every `user_repos` link of the old snapshots is copied to the new one (keeping the earliest link time), so no user loses the repo from their list.
- An unchanged SHA never re-indexes: `POST /repos` finds the `ready` row by `(owner, name, commit_sha)` and returns it with `200`.
- Pruning is best effort. If it fails the job is still `done`, and the next successful index prunes again.

## Alternatives considered
- **Keep every snapshot:** exact history, but storage grows with every commit.
- **Re-point links but also keep the old rows until a TTL:** safer for readers of the old id, at the cost of a scheduler and double the storage meanwhile.
- **Prune in the import request:** it would block the request and race with the worker.

## Consequences
- Old repo and job ids return `404` after a prune. The new id is in the user's list.
- Anything attached to an old snapshot is deleted with it by cascade: analyses, and later chat sessions with their citations (they point at line numbers of code that no longer exists). **Before chat ships (Phase 6), decide whether to keep a snapshot that has chat sessions.**
- A user who imports a repo at a newer commit sees the newer index everywhere; there is no way to view the old commit.
