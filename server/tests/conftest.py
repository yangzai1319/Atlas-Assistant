"""Pytest fixtures for Atlas Assistant server tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        env="test",
        data_dir=tmp_path / "data",
        vault_dir=tmp_path / "vault",
        media_dir=tmp_path / "media",
        artifacts_dir=tmp_path / "artifacts",
        jwt_secret="test-secret-key-for-unit-tests-only-32b",
        dev_token="test-dev-token",
        allow_dev_token=True,
        harness_mode="mock",
        context_soft_limit=120,
        l0_max_tokens=400,
        recall_max_tokens=600,
        send_undo_window_sec=0,
    )


@pytest.fixture()
def client(settings: Settings):
    app = create_app(settings)
    with TestClient(app) as tc:
        yield tc


@pytest.fixture()
def auth_headers(settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.dev_token}"}
