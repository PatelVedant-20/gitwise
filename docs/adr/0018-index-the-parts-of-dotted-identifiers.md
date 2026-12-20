# ADR-0018: Index the parts of dotted identifiers and paths in the full-text column
- Status: Accepted
- Date: 2026-12-20

## Context
Full-text search runs on `code_chunks.tsv`, a generated column built. That configuration's parser reads `bcrypt.hash` as a host name and `app/auth.py` as a file path, and indexes each as one token. A search for `hash`, `bcrypt` or `auth` therefore found nothing, although the code plainly contains those words. Calls such as `db.session.commit()` and `os.path.join()` are the usual way code names things, so this hid a lot of matches. Vector search often rescued a plain-language question, but a question that names an identifier depends on the word match.

## Decision
- The generated expression indexes the text twice in one vector: as written, and with `.`, `/`, `:` and `-` replaced by spaces (`regexp_replace(text, '[./:-]+', ' ', 'g')`).
  - The original text keeps whole names searchable: `bcrypt.hash` and `app/auth.py` still match as before.
  - The second copy adds the parts: `bcrypt`, `hash`, `app`, `auth`, `py`.
- The query side is unchanged. `search_terms` already keeps dotted names whole, and a whole name matches the first copy while a part matches the second.
- Migration `h8d0f2a36589` replaces the column and its GIN index. Postgres 16 cannot change a generated expression in place, so the column is dropped and added again. Adding a stored generated column rewrites the table, and that rewrite is the backfill, so existing rows need no separate step. The downgrade restores the old expression.
- Tests cover the parts of a dotted call, of a file path and of `:` separated names, that a word not in the code still matches nothing, and a migration test that seeds a chunk at the old revision, upgrades, checks it is found by its parts, and downgrades.

Measured on a copy of a development database with 7,010 chunks: the upgrade took about 1.9 s and the downgrade about 2.3 s. The GIN index grew from 3,048 kB to 3,320 kB (+9%) and the `code_chunks` table from 15.7 MB to 18.8 MB (+20%), almost all of it the larger `tsv` column.

## Alternatives considered
- **Expand the query only:** nothing to migrate, but the index holds only the glued token, so a search for `hash` cannot find it. Prefix or substring matching would need a trigram index and a scan, and is slower.
- **Replace the separators and index only the split text:** a smaller index, but then `bcrypt.hash` as one query would need rewriting into a phrase search, and ranking would change for every query. Keeping the original text keeps existing behaviour as a subset.
- **A custom text search configuration with its own parser:** the most precise, but a custom parser needs superuser rights and a C extension. That is not possible on the managed free-tier databases this project targets.
- **Also split camelCase and `_` in the index:** `search_terms` already expands camelCase queries into their parts, and `_` is kept inside a word by the parser. Splitting them in the index too would grow it further for little gain.

## Consequences
- A search for one part of a dotted name now returns chunks that were hidden before, so some queries return more results. They are still ordered by `ts_rank`, then reranked and fused with the vector results as before.
- The `code_chunks` table is about 20% larger in total. The one-off rewrite holds an exclusive lock on the table, so apply it while no import is running. Repositories need no re-import.
- A partial path such as `src/services` still misses, because the query parser reads it as one token that is in neither copy. Fixing it means expanding such terms in `search_terms`, which is not done here.
- The separator set is fixed in two places that must agree: `TSV_EXPRESSION` in the model, and the migration, which carries its own copy so it keeps working if the model changes later.
