"""The app warms the reranker in the background at startup, only when it is enabled."""

import asyncio

import pytest

from app import main
from app.core.config import Settings, get_settings
from app.main import create_app


async def run_lifespan(monkeypatch: pytest.MonkeyPatch, enabled: bool) -> list[bool]:
    settings: Settings = get_settings().model_copy(update={"rerank_enabled": enabled})
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    started: list[bool] = []
    finished: list[bool] = []

    async def fake_warm_up(received: Settings) -> bool:
        started.append(received.rerank_enabled)
        await asyncio.sleep(0.2)  # A slow model load
        finished.append(True)
        return True

    monkeypatch.setattr(main, "warm_up", fake_warm_up)
    app = create_app()
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0.02)  # The app is already serving while the load runs
        assert finished == []
    assert finished == []  # Shutdown cancels a load that has not finished
    return started


async def test_startup_warms_the_reranker_when_it_is_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await run_lifespan(monkeypatch, enabled=True) == [True]


async def test_startup_does_nothing_when_it_is_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    assert await run_lifespan(monkeypatch, enabled=False) == []
