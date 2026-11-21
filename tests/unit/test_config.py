"""Unit tests for config.py: the safety settings must always be correct."""

from pathlib import Path

import config
from config import ALLOWED_ROOTS, PROJECT_ROOT, SANDBOX


def test_allowed_roots_are_absolute() -> None:
    """Every allowed folder is a full path, so it never depends on where Kairo starts."""
    for root in ALLOWED_ROOTS:
        assert root.is_absolute(), f"Not an absolute path: {root}"


def test_sandbox_is_inside_project() -> None:
    """The sandbox is the 'sandbox' folder inside the kairo project."""
    assert SANDBOX.name == "sandbox"
    assert SANDBOX.is_relative_to(PROJECT_ROOT)


def test_config_file_is_not_inside_allowed_roots() -> None:
    """Kairo can never edit its own rules (D-07), so config.py is outside every allowed folder."""
    config_file = Path(config.__file__).resolve()
    for root in ALLOWED_ROOTS:
        assert not config_file.is_relative_to(root), (
            f"config.py is inside an allowed folder: {root}"
        )
