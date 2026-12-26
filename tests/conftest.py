"""Shared test setup. pytest loads this file automatically before every test."""

from pathlib import Path

import pytest

from agent import installed_apps, trash, uninstall_actions
from servers import (
    app_windows,
    browser_bridge,
    chrome_window,
    desktop_logic,
    hands,
    keyboard,
    screen,
    screen_logic,
)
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
def no_real_embeddings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Memory never asks the real Ollama for embeddings (D-61), also in servers started as their own program.
    A test that wants search by meaning passes a FakeEmbedder."""
    monkeypatch.setenv("KAIRO_EMBEDDINGS", "off")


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
    monkeypatch.setattr(installed_apps, "installed_apps", list)
    monkeypatch.setattr(installed_apps, "programs", list)


@pytest.fixture(autouse=True)
def no_real_uninstaller(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests must never start a real uninstaller (D-55). A test that needs one gives its own fake."""
    def refuse(*arguments: object, **options: object) -> None:
        raise AssertionError(f"A test tried to start a real uninstaller with {arguments}")

    monkeypatch.setattr(uninstall_actions, "launch", refuse)


@pytest.fixture(autouse=True)
def no_real_chrome(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never reach my real Chrome (D-36). A test that needs one gives a fake (tests/fakes.py)."""
    def refuse(*arguments: object, **options: object) -> None:
        raise AssertionError(f"A test tried to use the real Chrome with {arguments}")

    monkeypatch.setattr(browser_bridge, "send", refuse)
    monkeypatch.setattr(browser_bridge, "profiles", list)


@pytest.fixture(autouse=True)
def no_real_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never list or move the real windows on my screen (D-39, D-46). Tests that need windows give fakes."""
    def refuse(*arguments: object, **options: object) -> None:
        raise AssertionError(f"A test tried to use the real windows with {arguments}")

    monkeypatch.setattr(chrome_window, "list_windows", refuse)
    monkeypatch.setattr(chrome_window, "raise_window", refuse)
    monkeypatch.setattr(app_windows, "open_windows", refuse)
    for name in ("focused_spot", "browser_address", "foreground_window", "send_text", "press_enter"):
        monkeypatch.setattr(keyboard, name, refuse)  # never type on my keyboard or read my screen (D-47)


@pytest.fixture(autouse=True)
def no_real_voice_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never load the real voice-lock model (D-66): they pass a fake one (tests/unit/test_voice_lock.py).
    Nor Kairo's natural voice (D-68, NV-14): for tests it is not downloaded, so a Speaker uses Windows' voice as
    before, and opening the real model fails. Tests of the natural voice pass a fake one (tests/unit/test_kokoro.py)."""
    from interfaces import kokoro, voice_lock

    def refuse(*arguments: object) -> None:
        raise AssertionError("A test tried to load a real voice model")

    monkeypatch.setattr(voice_lock, "_open_model", refuse)
    monkeypatch.setattr(kokoro, "_open_engine", refuse)
    monkeypatch.setattr(kokoro, "model_files", lambda download=False, fetch=None: None)


@pytest.fixture(autouse=True)
def no_real_screen(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never look at my real screen (D-65). Tests that need one give a fake (tests/unit/test_screen.py)."""
    def refuse(*arguments: object, **options: object) -> None:
        raise AssertionError(f"A test tried to look at the real screen with {arguments}")

    for name in ("monitors", "grab", "windows_on_screen", "window_at", "elements", "screen_locked", "element_at",
                 "chrome_profile"):
        monkeypatch.setattr(screen, name, refuse)
    for name in ("click", "wheel", "press"):  # Kairo's hands (D-67): no test moves my real mouse or presses keys
        monkeypatch.setattr(hands, name, refuse)
    screen_logic.forget_look()  # no test clicks from another test's look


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
