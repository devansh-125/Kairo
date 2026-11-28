"""Kairo settings: which folders the tools are allowed to touch.

Every file tool imports its folders from here, so there is one single place to
change. Kairo itself can never edit this file: the protected zone in
servers/path_safety.py always refuses it (see D-07 and D-14).
"""

import os
from pathlib import Path

# The kairo folder: the folder this file lives in, as a full absolute path.
PROJECT_ROOT: Path = Path(__file__).resolve().parent

# Kairo's practice folder. Relative paths like "Downloads/a.pdf" start here (D-13).
SANDBOX: Path = PROJECT_ROOT / "sandbox"

# READ tools may look anywhere on these drives, except the blocked areas in
# path_safety.py (Kairo itself, secrets, Windows system, other users). See D-16.
# The sandbox comes first, so relative paths still mean the sandbox.
ALLOWED_ROOTS: list[Path] = [SANDBOX, Path("C:/"), Path("D:/")]

# Two zones (D-27):
# 1. WRITE tools (move, rename, create folder) change things WITHOUT asking me (logged and
#    undoable), so they stay here: the sandbox and my Desktop (D-26). The sandbox comes
#    first, so relative paths still mean the sandbox.
WRITE_ROOTS: list[Path] = [SANDBOX, Path.home() / "Desktop"]

# 2. DANGEROUS actions, like delete, ask me EVERY time on a card that shows exactly what will
#    happen (D-25), so they may reach anywhere READ can look, minus the same blocked areas.
#    agent/trash.py also protects Windows' main folders, system files and Kairo itself.
APPROVAL_ROOTS: list[Path] = [*ALLOWED_ROOTS]

# My own private folders that Kairo must never touch, on top of the built-in blocked areas.
# Example: Path(r"D:\Private")
EXTRA_BLOCKED: list[Path] = []

# Kairo's own data: the undo journal and its fallback trash (D-24). Outside the kairo
# folder, so it can never be pushed to GitHub, and inside AppData, which Kairo's tools
# can never open (path_safety.py blocks it).
DATA_DIR: Path = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Kairo"

# "Delete" sends files to the Windows Recycle Bin. Only files the Recycle Bin cannot
# safely keep go to Kairo's own trash instead, and are removed for good after this long.
TRASH_KEEP_HOURS: int = 24

# A DANGEROUS action waits this long for my approval, then its ticket expires (D-25):
# a plan from an hour ago may no longer be true, so Kairo must ask again.
APPROVAL_MINUTES: int = 10
