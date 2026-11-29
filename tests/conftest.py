"""Shared test setup. pytest loads this file automatically before every test."""

from pathlib import Path

import pytest

from agent import installed_apps, trash
from servers import desktop_logic
from tests.fakes import install_fake_windows


@pytest.fixture(autouse=True)
def temporary_activity_log(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test writes its activity log to a temporary file, never to the real logs/ folder."""
    log = tmp_path_factory.mktemp("logs") / "activity.jsonl"
    monkeypatch.setenv("KAIRO_LOG_FILE", str(log))
    return log


@pytest.fixture(autouse=True)
def temporary_data_dir(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test uses a temporary undo journal, trash and approvals, never the real ones in AppData."""
    folder = tmp_path_factory.mktemp("kairo-data")
    monkeypatch.setenv("KAIRO_DATA_DIR", str(folder))
    return folder


@pytest.fixture(autouse=True)
def no_real_recycle_bin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests must never put anything in my real Recycle Bin. A test that needs one uses a fake."""
    def refuse(paths: list[Path]) -> None:
        raise AssertionError(f"A test tried to use the real Recycle Bin with {paths}")

    monkeypatch.setattr(trash, "send_to_recycle_bin", refuse)


@pytest.fixture(autouse=True)
def no_real_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests must never open apps, change my volume, press media keys or lock my laptop (D-33).
    A test that needs one of these gives its own fake."""
    def refuse(*arguments: object, **options: object) -> None:
        raise AssertionError(f"A test tried to use the real desktop with {arguments}")

    for name in ("start_app", "write_volume", "press_key", "lock_workstation", "launch_explorer", "start_file"):
        monkeypatch.setattr(desktop_logic, name, refuse)


@pytest.fixture(autouse=True)
def no_real_installed_apps(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never depend on what is installed on my laptop (D-35). A test that needs apps gives fakes;
    test_installed_apps.py reads the real lists on purpose, by calling the readers directly."""
    monkeypatch.setattr(installed_apps, "installed_apps", lambda: [])


@pytest.fixture
def fake_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """A fake fixed drive with a fake Recycle Bin (tests/fakes.py), for tests that delete things."""
    return install_fake_windows(tmp_path, monkeypatch)


@pytest.fixture
def write_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary sandbox: the only place deletes and undo may reach in a test (it replaces
    APPROVAL_ROOTS), so relative paths like "Docs/notes.txt" never mean the real sandbox."""
    root = tmp_path / "sandbox"
    (root / "Docs").mkdir(parents=True)
    (root / "Docs" / "notes.txt").write_text("hello")
    (root / "Docs" / "plan.txt").write_text("plan")
    monkeypatch.setattr(trash, "APPROVAL_ROOTS", [root])
    return root
