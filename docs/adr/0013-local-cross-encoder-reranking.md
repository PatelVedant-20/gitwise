# ADR-0013: Rerank search results with a local cross-encoder, as an opt-in extra
- Status: Accepted
- Date: 2026-12-19

## Context
Hybrid search (vector plus full-text, fused with RRF) returns about 30 chunks. Only 8 to 12 fit the prompt, and which ones come first decides whether the answer can cite the right code. A cross-encoder reads the question and one chunk together and scores the pair, which is more accurate than comparing two separately made vectors. The hosting budget is free, so the model must run locally on a CPU, and it must not make the default install or the CI job heavy.

## Decision
- **Model:** `cross-encoder/ms-marco-MiniLM-L-6-v2` through `sentence-transformers`, named in `RERANK_MODEL` (never in code), switched on with `RERANK_ENABLED`. It is off by default.
- **Opt-in dependency:** `sentence-transformers` and `torch` are the `rerank` extra (`uv sync --extra rerank`). CI and the default Docker image do not install them (`--build-arg RERANK=true` adds them). Code imports the package only when the model loads, and mypy ignores it when it is missing.
- **CPU wheels on Linux:** PyPI's Linux `torch` is a CUDA build. `[tool.uv.sources]` sends it to PyTorch's CPU index (`torch 2.16.0+cpu`), and `torch` is named in the extra so the source applies (uv sources only cover direct dependencies). The lock holds no `nvidia-*`, `cuda-*` or `triton` packages.
- **Loaded once per process, never on the request path.** The model loads in a background thread, started at API startup when enabled (`warm_up`), or by the first question if that did not happen. A question that arrives while it loads, or after a failed load, keeps the fused search order. A failed load is retried after 5 minutes.
- **Scoring runs in a thread** (it is blocking CPU work), one prediction at a time, with a timeout (`RERANK_TIMEOUT_SECONDS`). A timeout, an exception or a wrong number of scores falls back to the fused order and is logged. Reranking can only improve an answer, never block it.
- **Selection:** the model scores at most `RERANK_CANDIDATES` fused results (30). The best `RERANK_TOP_N` (10) that fit `RERANK_MAX_TOKENS` (12,000, estimated as characters / 4, with 20 tokens per chunk for its header) are kept. A chunk too big for what is left is skipped for a smaller one. The best chunk is always kept.
- **Network:** the model weights (about 90 MB) are downloaded from the Hugging Face hub the first time the model loads. That is a network call outside the four modules named in the architecture rules; it is confined to `services/rerank.py`, happens once per machine, and is the only one.

## Measured (laptop CPU, Windows, torch 2.16 CPU)
- Cold load including the download: 74 s. This is why loading is off the request path.
- Scoring 30 chunks (median about 110 tokens, largest about 565): 3.4 to 3.9 s, warm. Roughly 0.12 s per chunk, so `RERANK_CANDIDATES` trades speed for recall.
- Install size: the virtual environment grew from 628 MB to 1,477 MB with the extra (about 850 MB). A Linux CPU build was not measured.

## Alternatives considered
- **An LLM as the reranker:** accurate, but every question would spend free-tier tokens and a second round trip.
- **ONNX Runtime with the exported model:** smaller and faster than torch, but needs an export step and extra code to keep in step with the model. Worth revisiting if the install size or the added time (see [testing.md](../testing.md#chat-first-token-timing)) matter.
- **No reranking:** keeps the install small. This remains the default behaviour whenever the model is off or unavailable.

## Consequences
- A fresh API process answers its first questions in fused order until the model has loaded.
- The reranker adds seconds to a question on a CPU. The measured first-token times, with and without it, are in [testing.md](../testing.md#chat-first-token-timing). On slower hardware lower `RERANK_CANDIDATES` or leave it off.
- Memory: the model and torch add several hundred MB of RAM to every process that loads it. Only the API process warms it up; workers never rerank.
