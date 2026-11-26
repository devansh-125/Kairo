"""Shared test setup. pytest loads this file automatically before every test."""

from pathlib import Path

import pytest

from agent import trash


@pytest.fixture(autouse=True)
def temporary_activity_log(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test writes its activity log to a temporary file, never to the real logs/ folder."""
    log = tmp_path_factory.mktemp("logs") / "activity.jsonl"
    monkeypatch.setenv("KAIRO_LOG_FILE", str(log))
    return log


@pytest.fixture(autouse=True)
def temporary_data_dir(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test uses a temporary undo journal and trash, never the real ones in AppData (D-24)."""
    folder = tmp_path_factory.mktemp("kairo-data")
    monkeypatch.setenv("KAIRO_DATA_DIR", str(folder))
    return folder


@pytest.fixture(autouse=True)
def no_real_recycle_bin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests must never put anything in my real Recycle Bin. A test that needs one uses a fake."""
    def refuse(path: Path) -> None:
        raise AssertionError(f"A test tried to use the real Recycle Bin with {path}")

    monkeypatch.setattr(trash, "send_to_recycle_bin", refuse)
