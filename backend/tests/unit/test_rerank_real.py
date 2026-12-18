"""The real cross-encoder. Skipped unless asked for: it downloads about 90 MB of weights.

uv sync --extra rerank
$env:RUN_SLOW_TESTS = "1"; uv run pytest -m slow
"""

import os

import pytest

from app.core.config import Settings
from app.services import rerank as rerank_module
from app.services.rerank import _Loader, load_scorer

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(os.getenv("RUN_SLOW_TESTS") != "1", reason="set RUN_SLOW_TESTS=1 to run"),
]

MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"


@pytest.fixture(scope="module")
def scorer() -> rerank_module.Scorer:
    pytest.importorskip("sentence_transformers")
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
