"""Kairo settings: which folders the tools are allowed to touch.

Every file tool imports ALLOWED_ROOTS from here, so there is one single
place to change. Kairo itself can never edit this file (see D-07).
"""

from pathlib import Path

# The kairo folder: the folder this file lives in, as a full absolute path.
PROJECT_ROOT: Path = Path(__file__).resolve().parent

# The only folder tools may touch during development (see D-02).
SANDBOX: Path = PROJECT_ROOT / "sandbox"

# Every folder the tools are allowed to touch. Add a folder here only on purpose.
ALLOWED_ROOTS: list[Path] = [SANDBOX]
