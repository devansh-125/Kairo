"""Unit tests for config.py: the safety settings must always be correct."""

from pathlib import Path

import pytest

import config
from config import ALLOWED_ROOTS, PROJECT_ROOT, SANDBOX, WRITE_ROOTS
from servers.path_safety import PathNotAllowedError, check_path


def test_allowed_roots_are_absolute() -> None:
    """Every allowed folder is a full path, so it never depends on where Kairo starts."""
    for root in ALLOWED_ROOTS + WRITE_ROOTS:
        assert root.is_absolute(), f"Not an absolute path: {root}"


def test_sandbox_is_inside_project() -> None:
    """The sandbox is the 'sandbox' folder inside the kairo project."""
    assert SANDBOX.name == "sandbox"
    assert SANDBOX.is_relative_to(PROJECT_ROOT)


def test_relative_paths_start_in_the_sandbox() -> None:
    """D-13: the first allowed folder is the sandbox."""
    assert ALLOWED_ROOTS[0] == SANDBOX


def test_write_roots_are_only_the_sandbox_for_now() -> None:
    """D-16: WRITE stays inside the sandbox until the undo journal and activity log exist."""
    assert WRITE_ROOTS == [SANDBOX]


def test_config_file_is_always_refused() -> None:
    """Kairo can never edit its own rules (D-07). config.py is now inside the allowed C:\\ drive,
    so the protected zone (D-14) must refuse it with the real, default settings."""
    with pytest.raises(PathNotAllowedError, match="part of Kairo itself"):
        check_path(str(Path(config.__file__).resolve()))
