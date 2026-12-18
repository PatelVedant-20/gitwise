# ADR-0008: Who can read a repo, and what a repeat import does
- Status: Accepted (amended 2026-12-18: `user_repos` link table)
- Date: 2026-12-18

## Context
`repositories` has one row per `(owner, name, commit_sha)`, shared between users (Phase 3). Importing a commit that is already indexed reuses the existing row. Everything indexed is public GitHub code, so there is no private data to protect.

## Decision
- **Links.** `user_repos(user_id, repo_id, created_at)` records which users have imported a repo. `POST /repos` creates the caller's link on every path (200 and 202), and repeating it changes nothing.
- **Listing.** `GET /repos` lists the repos the user is linked to, newest link first.
- **Reading.** A user can read a repo, and the job behind it, if they are linked to it **or** its status is `ready`. Anything else is `404 not_found` (never 403, so ids do not leak existence).
- **Repeat imports.** A `ready` commit returns `200`. A `queued` or `indexing` one returns `202` with the shared live job, so every importer can follow the same job. A `failed` one is reset and re-queued once.
- **Ownership.** `repositories.user_id` only records the first importer and is no longer used for access. Its foreign key is `ON DELETE SET NULL`, so deleting that user does not delete a repo other users are linked to.
- Two imports racing on the same commit are settled by the unique constraint: the loser reads the winner's row.

## Alternatives considered
- **Owner-only reads:** breaks the `200 existing repo` flow for a second user.
- **Copy the data per user:** multiplies chunks and vectors against the 1 GB database cap.
- **Keep one owner and take over on retry (the first version):** needed special cases (409 while someone else was importing) and hid repos from the other users.

## Consequences
- Every user has their own dashboard entry for a shared repo, and the 409 `import_in_progress` case is gone.
- Deleting a user removes only their links. A repo with no links and no one reading it is not cleaned up yet; pruning old commits is covered in ADR-0010.
- Repo ids are sequential, so any signed-in user can read any `ready` repo by id. Acceptable because the data is public.
