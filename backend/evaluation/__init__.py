"""Retrieval and answer-quality evaluation. Local and opt-in: nothing here runs in CI.

Anything that calls a real model provider needs EVAL_REAL=1, is limited by
EVAL_MAX_EMBED_TEXTS and EVAL_MAX_GEN_REQUESTS, and stores every real result in a git-ignored
folder so scoring again never calls the provider. See docs/evaluation.md.
"""
