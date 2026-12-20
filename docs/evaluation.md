# Evaluation

How well does GitWise find the right code and answer from it? This page records what was
measured, how, and what the numbers can and cannot say.

**Status: one of three repositories has been run.** `kvesteri/validators` is done (below).
`uuidjs/uuid` and `sindresorhus/conf` are **pending**: their questions are written and frozen,
but nothing has been run on them, so there are no numbers for them yet and none should be
assumed.

## Read this first

* **The sample is small.** The run has 10 questions: 7 answerable and not about a test file, 1
  about a test file, 2 that cannot be answered. One question is 10 to 14 percent of any figure.
  Everything is therefore given as a count out of its sample size, and a difference of one
  question between two settings is not evidence of anything.
* **One repository, one model, one day.** The questions were written by the author of the
  pipeline, from the code at the pinned commit. They are not a neutral benchmark.
* **"Citation valid" means the cited file and lines exist. It does not mean the lines prove the
  claim.** Whether they do was checked by hand on a sample (see Citations).
* **One of the 20 planned answers is missing** (`val-04` without the reranker; see Failures).
  Nothing was retried, tuned or replaced.

## What was run

| | |
|---|---|
| Repository | `kvesteri/validators` (Python, MIT), 258 chunks embedded |
| Commit | `22786cc6e7283a0fa452c179797e447f798db9f0` (pinned) |
| Date | 2026-12-20 (UTC) |
| Answer model | `gemini/gemini-3.5-flash-lite` for all 19 answers; no fallback model |
| Embedding model | `gemini/gemini-embedding-001` |
| Reranker | `cross-encoder/ms-marco-MiniLM-L-6-v2`, local, used only in the `rerank-on` setting |
| Questions | `backend/evaluation/questions/validators.json` (10, frozen before the run) |
| Sent to the providers | 268 embedding texts (258 chunks and 10 questions); 19 answers, 95,376 prompt tokens and 2,736 answer tokens, plus one request that failed |

The questions were committed before the first real run and were not changed after seeing any
result.

### Method

Each question goes through the application's own code: the file filters, chunker and embedding
policy (ADR-0017) build the index; hybrid search (vector and full text, fused with RRF) finds
30 candidates; the reranker either keeps that order (`rerank-off`) or reorders the candidates
with the cross-encoder (`rerank-on`); the prompt builder cuts the result to the prompt budget;
the model answers. Both settings use the same question, the same index and the same query
embedding, so they can be compared question by question.

What is different from a chat in the product:

* No repository summary is in the prompt. A product chat includes one; the evaluation skips it
  because writing it costs model requests.
* One answer model and no fallback. If a limit is hit, the run pauses instead of switching.
* The reranker timeout is 120 s instead of 15 s, so a slow CPU cannot silently turn
  `rerank-on` into `rerank-off`. All 10 `rerank-on` questions were reranked.

### Measures

* **Retrieval hit.** An expected file is among the chunks chosen for the prompt (at most 10
  chunks). Also reported: among all 30 search results, and among the excerpts the prompt really
  contained. "Any expected file" is a lenient test; a second column counts questions where
  every expected file was chosen.
* **Citation validity.** Every `[path:Lstart-Lend]` in the model's raw answer is read with the
  application's own citation parser and checked against the pinned checkout: the file must
  exist and the lines must be inside it. The raw answer is used, before the application drops
  citations it cannot verify.
* **Citing an expected file.** The answer has a valid citation to an expected file. This is the
  closest match to the roadmap's "citation hit", and it is the only number here that is
  compared with the 80 percent target.
* **Refusal.** For a question the code cannot answer: the answer says so, and none of its
  citations point at something that does not exist. Whether an answer "says so" is decided by
  phrases, which is approximate; the answers are quoted below so it can be checked.

## Results: `kvesteri/validators`

Counts are out of the questions that have a stored answer. `rerank-off` has 9 of 10 answers,
`rerank-on` has 10 of 10.

### Answerable questions, not about a test file (7 asked)

| | rerank-off | rerank-on |
|---|---|---|
| answers | 6 of 7 | 7 of 7 |
| expected file among the chosen chunks | 6 / 6 | 7 / 7 |
| expected file among the 30 search results | 6 / 6 | 7 / 7 |
| every expected file among the chosen chunks | 6 / 6 | 6 / 7 |
| citations that exist in the checkout | 26 / 26 | 24 / 24 |
| answers with a citation, all of them real | 6 / 6 | 7 / 7 |
| answers with a valid citation to an expected file | 6 / 6 | 7 / 7 |

### Question about a test file (1 asked: `val-06`)

Reported on its own because test files are not embedded (ADR-0017) and are found only by
words, so this question depends on the full-text half of the search.

| | rerank-off | rerank-on |
|---|---|---|
| `tests/test_validation_failure.py` among the chosen chunks | 1 / 1 | 1 / 1 |
| citations that exist | 3 / 3 | 3 / 3 |
| valid citation to the expected file | 1 / 1 | 1 / 1 |

It was found in both settings. One question cannot show that keyword-only retrieval is
reliable.

### Questions with no answer in the code (2 asked: `val-09`, `val-10`)

| | rerank-off | rerank-on |
|---|---|---|
| answer says it cannot be found | 2 / 2 | 2 / 2 |
| invented a citation | 0 / 2 | 0 / 2 |
| refused and invented nothing | 2 / 2 | 2 / 2 |
| cited anything at all | 1 / 2 | 0 / 2 |

The one citation (`rerank-off`, `val-10`) is `README.md:L1-L56`, which exists. It is given as a
place to look, not as support for a claim. Both settings pointed the reader at a directory or a
file name, as the prompt tells the model to. In `val-09` the `rerank-on` answer suggested
`src/validators/web.py` "or a dedicated file if one exists"; that file does not exist, but it is
phrased as a guess, not a citation, and the scorer does not count it.

### Against the roadmap targets

* **Citation hit of 80 percent:** answers with a valid citation to an expected file are
  7 of 7 (`rerank-off`, answers that exist; 7 of 8 if the missing answer is counted as a miss)
  and 8 of 8 (`rerank-on`), counting the test question. That is above 80 percent, on 8 answerable
  questions. It does not show the rate would hold on more.
* **p95 first token under 2 s:** not measured here. It is measured with a fake model and no
  network in [testing.md](testing.md): met without the reranker, missed with it.

### Reranker on versus off

Same questions, same index, same query embedding. On the 6 answerable questions both settings
answered, every figure is the same except one:

* The expected file was chosen in all 6 questions in both settings. Retrieval hit rate does not
  separate the settings: the expected file was already among the 30 search results every time,
  so the reranker had nothing to rescue.
* `val-07` needs two files (`domain.py` and `_tld.txt`). `rerank-off` chose both; `rerank-on`
  chose `domain.py` only. The `rerank-on` answer is still right (it names `_tld.txt` from a
  line of `domain.py`), so the loss did not cost an answer here.
* `rerank-on` chose fewer chunks (as few as 2, for `val-04`) where `rerank-off` filled the
  prompt with up to 9, including near-duplicate documentation pages (`docs/*.md` and `.rst`).

Taken together: on this repository and these questions, the reranker made no measurable
difference to hit rate or citations. That is the honest reading; it is not a finding that the
reranker is useless, only that this test is too easy and too small to see an effect. Its cost
is a separate matter (latency, in `testing.md`).

### Correctness of the answers (read by hand)

The scorer does not judge whether an answer is right. The 19 answers were read against the
pinned code by the author of this page (15 to answerable questions, 4 to unanswerable):

* All 15 answers to answerable questions state the facts the question asked for
  (`RAISE_VALIDATION_ERROR` set to `True`; `length` calls `between` and raises `ValueError` for
  a negative bound; the 64 and 253 limits and the five `email` options; Luhn and `False` for a
  non-digit; `>=3.11`, `setuptools`, `crypto-eth-addresses`; `PYVLD_CACHE_TLD` and `_tld.txt`;
  `True`, `True`, `None` and `validate_scheme` for `url`; the three behaviours the test file
  checks).
* A mechanical fact check was also run (does each expected phrase appear in the answer). It
  under-counts badly, for example 0 of 3 for `val-06` whose answers are correct, because the
  phrases are descriptions, not quotations. It is in the per-question output but should not be
  used as a measure.

### Citations: valid and supporting

Fourteen citations were opened at the pinned commit and compared with the claim they follow
(`email.py:L63` holds the 64 and 253 test; `url.py:L171`, `L173`, `L175` and `L178` hold the four
defaults; `utils.py:L76-L77` the environment check; `length.py:L40-L43` and `L45`;
`card.py:L34-L40`; `pyproject.toml:L35` and `L50`; `domain.py:L116`; and others). All
supported their claim. That is a sample, not an audit of all 57 citations in the answers.

## Failures and misses

* **`val-04` with `rerank-off` has no answer.** The request reached Gemini and the network cut
  the stream part-way (`WinError 64`, connection reset). It was not retried: the limit for the
  repository was 20 requests and a retry would have been a 21st. The comparison above is
  therefore 9 against 10 answers on that setting.
* **The embedding step paused twice** on the provider's per-minute limit (the first batch of 50
  texts, then a second pause at 250 of 268). Both pauses were about a minute; the same command
  was run again and continued where it stopped. Nothing was embedded twice. This is a limit of
  the free tier, not a defect in the answers.
* **`rerank-on` dropped `_tld.txt` for `val-07`** (see above).
* No question was dropped, edited or re-asked, and no answer was replaced.

## Limits of these numbers

* 10 questions, 1 repository, 1 answer model. Do not read them as rates.
* Written by the author of the pipeline. The questions favour things that are in the code and
  have exact values, which a retrieval system finds well.
* Retrieval hit is lenient (any expected file, 10 chunks) and was 100 percent in both settings,
  so it could not separate them.
* Refusal is detected by phrases. Citation validity checks existence, not meaning.
* No summary in the prompt; one model; no fallback.
* `uuid` and `conf` are pending. They are TypeScript, which exercises the chunker differently,
  and `conf` has one very large source file. Results there may differ.

## Reproducing and extending

Everything lives in `backend/evaluation/`. A real run needs `EVAL_REAL=1` and limits on what it
may send; scoring calls nothing.

```powershell
cd backend
uv run python -m evaluation.run plan    validators      # what a real run would send
$env:EVAL_REAL = "1"; $env:EVAL_MAX_EMBED_TEXTS = "300"; $env:EVAL_MAX_GEN_REQUESTS = "20"
uv run python -m evaluation.run collect validators --rerank both
uv run python -m evaluation.run score   validators      # offline, from stored answers
```

The run uses its own database (`gitwise_eval`) and Redis database 13, never the application's.
Stored answers and embeddings are in `backend/.eval_cache` (not committed), so scoring again
costs nothing. The provider quota is account-wide: stop other jobs that use the same key first.

Next: the same steps for `uuidjs/uuid` and `sindresorhus/conf`, one repository at a time, and
a table here for each.
