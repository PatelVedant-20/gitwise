"""The real cross-encoder. These are the 2 tests a normal run reports as skipped.

They load the actual model (about 90 MB of weights, downloaded on first use) and take a while,
so CI never runs them and the model is not a dependency of the app (ADR-0013). Everything
else about the reranker is tested with a fake scorer in test_rerank.py.

    uv sync --extra rerank
    $env:RUN_SLOW_TESTS = "1"; uv run pytest -m slow -rs

With RUN_SLOW_TESTS=1 but the extra missing, they fail with that instruction instead of
skipping, so a deliberate run can never pass by running nothing.
"""

import os

import pytest

from app.core.config import Settings
from app.services import rerank as rerank_module
from app.services.rerank import _Loader, load_scorer

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        os.getenv("RUN_SLOW_TESTS") != "1",
        reason="real reranker model: set RUN_SLOW_TESTS=1 (needs `uv sync --extra rerank` and "
        "a 90 MB download)",
    ),
]

MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"


@pytest.fixture(scope="module")
def scorer() -> rerank_module.Scorer:
    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        pytest.fail("RUN_SLOW_TESTS=1 needs the rerank extra: run `uv sync --extra rerank`")
    rerank_module._loader = _Loader()
    loaded = load_scorer(Settings(rerank_enabled=True, rerank_model=MODEL))  # type: ignore[call-arg]
    assert loaded is not None, "the model did not load"
    return loaded


def test_a_relevant_passage_beats_an_irrelevant_one(scorer: rerank_module.Scorer) -> None:
    passages = [
        "File: app/render.py\n\ndef draw_chart(data):\n    plot(data)",
        "File: app/auth.py\nSymbol: hash_password\n\n"
        "def hash_password(password):\n    return bcrypt.hash(password)",
        "File: README.md\n\nInstall with pip and run the tests.",
    ]
    scores = scorer("where is the password hashed?", passages)
    assert len(scores) == 3 and scores.index(max(scores)) == 1


def test_thirty_chunks_are_scored_in_a_reasonable_time(scorer: rerank_module.Scorer) -> None:
    import time

    passages = [f"File: app/m{i}.py\n\ndef f{i}():\n    return {i}" for i in range(30)]
    started = time.perf_counter()
    scores = scorer("what does f7 return?", passages)
    assert len(scores) == 30 and time.perf_counter() - started < 30
