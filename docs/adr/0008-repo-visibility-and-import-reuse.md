# ADR-0008: Who can read a repo, and what a repeat import does
- Status: Accepted
- Date: 2026-12-18

## Context
`repositories` has one row per `(owner, name, commit_sha)`, shared between users (Phase 3). Importing a commit that is already indexed returns the existing row. If reads were owner-only, a second user would get a repo id they cannot open. Everything indexed is public GitHub code, so there is no private data to protect.

## Decision
- A signed-in user can read a repo, and the job behind it, if they own it **or** its status is `ready`. Anything else returns `404 not_found` (never 403, so ids do not leak existence).
- `GET /repos` lists only the repos the user owns.
- Importing a commit that is `ready` returns `200` with the existing row. One that is `queued` or `indexing` and owned by the same user returns `202` with the live job. If another user owns it, the response is `409 import_in_progress`. A `failed` one is reset and re-queued, and the retrying user takes it over.
- Two imports racing on the same commit are settled by the unique constraint: the loser reads the winner's row.

## Alternatives considered
- **Owner-only reads:** simplest, but breaks the `200 existing repo` flow for a second user.
- **A `user_repos` link table:** correct and gives each user their own list, but needs a migration and a data model decision that belongs with later features.
- **Copy the data per user:** multiplies chunks and vectors against the 1 GB database cap.

## Consequences
- A second user's list does not show a repo they imported but do not own. Fix with a link table when it matters.
- Deleting the owner deletes the shared repo (Phase 3 behaviour).
- Repo ids are sequential, so anyone signed in can read any `ready` repo by id. Acceptable because the data is public.
