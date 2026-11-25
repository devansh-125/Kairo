"""Shared test setup. pytest loads this file automatically before every test."""

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def temporary_activity_log(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test writes its activity log to a temporary file, never to the real logs/ folder."""
    log = tmp_path_factory.mktemp("logs") / "activity.jsonl"
    monkeypatch.setenv("KAIRO_LOG_FILE", str(log))
    return log
