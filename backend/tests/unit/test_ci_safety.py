"""Tests and CI must never need a model download or a provider key."""

import subprocess
import sys

import pytest

from app.core.config import Settings


def test_the_reranker_is_off_unless_it_is_turned_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RERANK_ENABLED", raising=False)
    assert Settings(_env_file=None).rerank_enabled is False  # type: ignore[call-arg]


def test_importing_the_app_does_not_load_the_model_libraries() -> None:
    """torch and sentence-transformers are heavy and optional (the `rerank` extra)."""
    code = (
        "import sys; import app.main; "
        "bad = [m for m in ('torch', 'sentence_transformers') if m in sys.modules]; "
        "sys.exit(1 if bad else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_the_evaluation_harness_is_off_unless_it_is_switched_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CI and the test suite must never reach a real provider through the evaluation code."""
    from evaluation.budget import EvalSettings

    monkeypatch.delenv("EVAL_REAL", raising=False)
    settings = EvalSettings.from_env()
    assert settings.real is False
    with pytest.raises(SystemExit):
        settings.require_real()


def test_importing_the_evaluation_code_does_not_load_a_provider_or_touch_the_network() -> None:
    code = (
        "import sys, socket\n"
        "def deny(*a, **k): raise SystemExit('network used at import')\n"
        "socket.socket.connect = deny\n"
        "import evaluation.budget, evaluation.cache, evaluation.providers\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
