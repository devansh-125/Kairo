"""Unit tests for config.py: the safety settings must always be correct."""

from pathlib import Path

import pytest

import config
from config import ALLOWED_ROOTS, APPROVAL_ROOTS, PROJECT_ROOT, SANDBOX
from servers.path_safety import PathNotAllowedError, check_path


def test_allowed_roots_are_absolute() -> None:
    """Every allowed folder is a full path, so it never depends on where Kairo starts."""
    for root in ALLOWED_ROOTS + APPROVAL_ROOTS:
        assert root.is_absolute(), f"Not an absolute path: {root}"


def test_sandbox_is_inside_project() -> None:
    """The sandbox is the 'sandbox' folder inside the kairo project."""
    assert SANDBOX.name == "sandbox"
    assert SANDBOX.is_relative_to(PROJECT_ROOT)


def test_relative_paths_start_in_the_sandbox() -> None:
    """D-13: the first allowed folder is the sandbox."""
    assert ALLOWED_ROOTS[0] == SANDBOX


def test_kairo_may_change_what_it_may_read_and_the_sandbox_comes_first() -> None:
    """D-64: moves happen at once anywhere READ can look (journaled, undoable). The sandbox stays first, so
    relative paths still mean the sandbox (D-13)."""
    assert APPROVAL_ROOTS[0] == SANDBOX


def test_sending_waits_a_short_countdown() -> None:
    """D-64: long enough to say "no", short enough to feel instant."""
    assert 2 <= config.COUNTDOWN_SECONDS <= 5


def test_delete_reaches_what_read_reaches() -> None:
    """D-27: delete asks me every time, so it may reach anywhere READ can look (same blocked areas)."""
    assert config.APPROVAL_ROOTS == ALLOWED_ROOTS


def test_kairo_and_my_main_folders_stay_protected() -> None:
    """D-26 and D-27 with the REAL settings: Kairo, the folders around it, my main Windows folders
    and system files can never be deleted. (Dry runs only: nothing is ever deleted here.)"""
    from agent.trash import TrashError, delete

    with pytest.raises(PathNotAllowedError, match="part of Kairo itself"):
        check_path(str(PROJECT_ROOT / "config.py"), APPROVAL_ROOTS)
    with pytest.raises(PathNotAllowedError, match="part of Kairo itself"):
        delete(str(PROJECT_ROOT), dry_run=True)
    with pytest.raises(TrashError, match="holds part of Kairo"):
        delete(str(PROJECT_ROOT.parent), dry_run=True)  # my Desktop; D:\a\Kairo on GitHub's computer (D-49)
    with pytest.raises(TrashError, match="holds part of Kairo|main Windows folders"):
        delete(str(Path.home() / "Desktop"), dry_run=True)
    for main_folder in ("Documents", "Downloads"):
        with pytest.raises(TrashError, match="main Windows folders"):
            delete(str(Path.home() / main_folder), dry_run=True)
    with pytest.raises(TrashError, match="whole allowed folder or drive"):
        delete("D:\\", dry_run=True)


def test_kairo_data_is_outside_the_project_and_blocked() -> None:
    """D-24: the undo journal and Kairo's trash can never be pushed to GitHub (not in the kairo
    folder) and never reached by Kairo's own tools (AppData is a blocked area)."""
    assert not config.DATA_DIR.is_relative_to(PROJECT_ROOT)
    with pytest.raises(PathNotAllowedError, match="may hold secrets"):
        check_path(str(config.DATA_DIR / "Trash" / "notes.txt"))
    assert config.TRASH_KEEP_HOURS == 24


def test_config_file_is_always_refused() -> None:
    """Kairo can never edit its own rules (D-07). config.py is now inside the allowed C:\\ drive,
    so the protected zone (D-14) must refuse it with the real, default settings."""
    with pytest.raises(PathNotAllowedError, match="part of Kairo itself"):
        check_path(str(Path(config.__file__).resolve()))
