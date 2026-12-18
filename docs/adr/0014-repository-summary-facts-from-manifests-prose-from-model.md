# ADR-0014: The repository summary takes its facts from manifests and only its prose from the model
- Status: Accepted
- Date: 2026-12-20

## Context
After indexing, a repository gets an overview page: what it is, its stack and how to run it. A model can write the first part well. It cannot be trusted with the other two: a wrong framework or an invented command (`npm run start` in a project with no such script) sends a reader down a dead end, and the free-tier models are rate limited and sometimes retired.

## Decision
- **Facts are deterministic.** `analysis/stack.py` reads `package.json`, `pyproject.toml` and `requirements*.txt` as text (nothing is installed or run) and reports languages by lines of code, frameworks and tools from a fixed table, and run steps. A run step exists only when a manifest states it: an npm `scripts` entry (`dev`, `start`, `build`, `test`), a console script in `[project.scripts]`, Django's `manage.py` next to a Django dependency, or `pytest` among the dependencies. Install steps follow from the manifest type. If nothing states how to start the project, there is no run step. This is deliberate.
- **The model writes prose only.** `services/summary.py` sends the README, the stack facts and the five most imported source files (path, size, importers and symbol names; no code) in a prompt of at most `SUMMARY_PROMPT_TOKENS` (2500), and asks for 3 to 5 sentences. The system rules forbid commands and invented details, and the README is delimited as untrusted data. The reply is cleaned (no code blocks, headings or labels, at most 1200 characters) and stored as `repo_summaries.summary`.
- **Failure never fails the index.** If the model is unset, unavailable, rate limited or returns something unusable, the row is still stored with the facts and an empty overview. The API reports `status: "missing"` with the facts present. Any exception in the stage is caught and logged; the job still finishes `done`.
- **Regeneration.** The analysis re-run (`POST /repos/{id}/analysis`) writes the overview if it is missing, and never rewrites an existing one, so it spends no quota on a summary that is fine.
- **Where it runs.** The `summarizing` stage of `ingest_repo`, after embedding. The text comes from the stored chunks, because the downloaded files are deleted after parsing and embedding may finish hours later.
- **Storage.** One `repo_summaries` row per repository snapshot: `summary` (empty string means missing), `stack` and `run_steps` as JSON. `architecture` is left untouched by the upsert.

## Consequences
- A project that documents its run command only in the README gets no run step. The overview prose may mention it, but the page will not show it as a command.
- The framework table is short. A framework not in it is simply not listed.
- Mixed repositories list every framework found (the fixture repository lists React, Express, Django and Flask). The page does not guess which one is "the" framework.
- One extra model call per repository, about 1.5k to 2.5k input tokens.
