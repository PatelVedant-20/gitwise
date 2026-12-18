# ADR-0015: The architecture overview takes its structure from the dependency graph and only its labels from a model
- Status: Accepted
- Date: 2026-12-20

## Context
The architecture page shows module groups and how they depend on each other. A model can name a group well ("Web client") but cannot be trusted to decide which groups exist or which import which. An invented connection would be a plain lie on a page people use to learn a codebase. The free-tier models also return malformed JSON from time to time.

## Decision
- **Structure is computed.** `analysis/architecture.py` groups the code files by folder (the same `folder:<path>` ids the graph endpoint uses) and counts imports between groups. Documentation and data files (markdown, JSON, YAML, TOML) are not modules and are left out. The depth is the fewest folder levels, up to three, that give at least three groups, so a repo with everything under `src/` is opened one level. At most 12 groups and 40 connections are kept, largest first, and `truncated` says when something was cut. Output is stable for any input order.
- **Plain labels always exist.** Without a model, a group's label is its folder name and its description is built from counts ("3 files, 100 lines, mostly python. Most used: app/service.py."). `source` is `deterministic`.
- **The model labels groups, nothing else.** The prompt carries the group ids, sizes, languages, key file names, the connection counts and (bounded) the overview, never code. The reply must be one JSON object naming every given group id exactly once and no other id, validated with Pydantic. Labels and descriptions are stripped of markup and control characters and cut to 40 and 300 characters. A reply that does not pass is rejected whole, never repaired.
- **One retry, then the plain version.** An invalid reply earns one retry that includes the rejected reply and the reason. If that fails too, the plain labels are stored and none of the model's text is kept. A provider error (rate limit, outage, key) does not retry, since asking again at once would not help.
- **Never fails the index.** The stage runs after the overview. Each step is guarded separately, so one failing does not stop the other.
- **Regeneration.** The analysis re-run labels the architecture when none is stored, or when only plain labels are stored and a model is available. A model-labelled architecture is never rewritten.
- **Storage and API.** The result is stored in `repo_summaries.architecture`. `GET /repos/{id}/architecture` returns it with `source` and `generated_at`. If nothing is stored it computes the plain version on the fly and stores nothing.

## Consequences
- Labels can be wrong or bland, but the boxes and arrows cannot be.
- A very large repo shows its biggest 12 folders. Smaller ones are not drawn.
- Flat repos (everything at the top level) get one group. The page then has nothing to say, which is correct.
- Hosted models see folder and file names. Code and secrets never reach them.
