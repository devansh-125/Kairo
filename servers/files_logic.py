"""File tools logic: the plain functions behind files_server's MCP tools.

Layer 1 (plain functions). No MCP here, so everything can be unit-tested.
Every function passes each path through check_path() before touching the disk,
and lists and searches hide anything in a blocked area (see path_safety.py).
Tests: F-LS, F-FI and F-SR in TEST_CASES.md.
"""

import os
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from config import ALLOWED_ROOTS
from servers.path_safety import blocked_reason, check_path

MAX_LIST_ITEMS = 200
MAX_SEARCH_RESULTS = 200

# A search of a whole drive could take minutes. Stop after this and say so.
MAX_SEARCH_SECONDS = 20

# Huge folders full of program files nobody searches for. Search skips them.
SKIP_FOLDERS = {"node_modules", ".git", ".venv", "venv", "__pycache__", ".cache", ".hypothesis"}


class FileToolError(ValueError):
    """An expected problem, like a missing file. The message is written for the model."""


# ---------- Tools ----------


def list_folder(folder: str = ".", allowed_roots: list[Path] | None = None) -> dict[str, Any]:
    """List what is directly inside one folder: folders first, then files, by name."""
    roots = _roots(allowed_roots)
    path = check_path(folder, roots)
    _require_folder(path, roots)
    visible = [entry for entry in _safe_iterdir(path) if blocked_reason(entry) is None]
    entries = sorted(visible, key=lambda entry: (not _is_real_folder(entry), entry.name.lower()))
    return {
        "folder": _display(path, roots),
        "items": [_describe(entry, roots) for entry in entries[:MAX_LIST_ITEMS]],
        "truncated": len(entries) > MAX_LIST_ITEMS,
    }


def file_info(path: str, allowed_roots: list[Path] | None = None) -> dict[str, Any]:
    """Name, type, size, extension and dates of one file or folder."""
    roots = _roots(allowed_roots)
    full_path = check_path(path, roots)
    if not full_path.exists():
        raise FileToolError(f"Not found: {_display(full_path, roots)}")
    info = _describe(full_path, roots)
    stat = full_path.stat()
    info["created"] = _when(getattr(stat, "st_birthtime", stat.st_ctime))
    if info["type"] == "file":
        info["extension"] = full_path.suffix.lower()
    return info


def search_files(
    name_contains: str = "",
    extension: str = "",
    modified_within_days: int | None = None,
    folder: str = ".",
    limit: int = 50,
    allowed_roots: list[Path] | None = None,
) -> dict[str, Any]:
    """Find files by part of the name, extension and/or date, in a folder and all its subfolders."""
    roots = _roots(allowed_roots)
    _check_search_numbers(limit, modified_within_days)
    start = check_path(folder, roots)
    _require_folder(start, roots)

    name_part = name_contains.strip().lower()
    wanted_extension = _normalize_extension(extension)
    newer_than = None
    if modified_within_days is not None:
        newer_than = datetime.now() - timedelta(days=modified_within_days)

    # Count EVERY match, but only describe the first `limit` ones.
    # So the model gets an exact total without thousands of names (see DEVLOG: screenshot count).
    results: list[dict[str, Any]] = []
    total_found = 0
    deadline = time.monotonic() + MAX_SEARCH_SECONDS
    for file in _walk_files(start):
        if time.monotonic() > deadline:
            return _search_result(results, total_found, stopped_early=True)
        if not _matches(file, name_part, wanted_extension, newer_than):
            continue
        total_found += 1
        if len(results) < limit:
            results.append(_describe(file, roots))
    return _search_result(results, total_found, stopped_early=False)


# ---------- Helpers ----------


def _roots(allowed_roots: list[Path] | None) -> list[Path]:
    """Use the given roots (tests) or the ones from config.py (real use)."""
    return ALLOWED_ROOTS if allowed_roots is None else allowed_roots


def _display(path: Path, roots: list[Path]) -> str:
    """Show a path inside the first allowed folder as a short relative path (D-13), others in full."""
    first_root = roots[0].resolve()
    if path.is_relative_to(first_root):
        return path.relative_to(first_root).as_posix()
    return str(path)


def _is_link(path: Path) -> bool:
    """True for symlinks and Windows junctions: shortcuts that may point outside the sandbox."""
    return path.is_symlink() or path.is_junction()


def _is_real_folder(path: Path) -> bool:
    """True for a normal folder, False for files and for links that point to folders."""
    return path.is_dir() and not _is_link(path)


def _describe(path: Path, roots: list[Path]) -> dict[str, Any]:
    """Name, short path, type, size and modified date. Never follows a link."""
    info: dict[str, Any] = {"name": path.name, "path": _display(path, roots)}
    if _is_link(path):
        info["type"] = "link"
        return info
    stat = path.stat()
    if path.is_dir():
        info["type"] = "folder"
    else:
        info["type"] = "file"
        info["size_bytes"] = stat.st_size
    info["modified"] = _when(stat.st_mtime)
    return info


def _when(timestamp: float) -> str:
    """Turn a timestamp into local time like '2026-11-23 14:05'."""
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


def _require_folder(path: Path, roots: list[Path]) -> None:
    """Refuse a folder that does not exist, or that is really a file."""
    if not path.exists():
        raise FileToolError(f"Folder not found: {_display(path, roots)}")
    if not path.is_dir():
        raise FileToolError(f"Not a folder: {_display(path, roots)}")


def _check_search_numbers(limit: int, modified_within_days: int | None) -> None:
    """Refuse a limit outside 1-200 and a negative number of days."""
    if not 1 <= limit <= MAX_SEARCH_RESULTS:
        raise FileToolError(f"limit must be between 1 and {MAX_SEARCH_RESULTS}, got {limit}.")
    if modified_within_days is not None and modified_within_days < 0:
        raise FileToolError(f"modified_within_days cannot be negative, got {modified_within_days}.")


def _normalize_extension(extension: str) -> str:
    """'pdf', '.PDF' and ' .pdf ' all become '.pdf'. Empty stays empty (any type)."""
    cleaned = extension.strip().lower()
    if cleaned and not cleaned.startswith("."):
        cleaned = "." + cleaned
    return cleaned


def _safe_iterdir(folder: Path) -> list[Path]:
    """Everything directly inside a folder. A folder Windows will not let us read gives a clear error."""
    try:
        return list(folder.iterdir())
    except PermissionError as error:
        raise FileToolError(f"Windows does not allow reading this folder: {folder}") from error


def _walk_files(folder: Path) -> Iterator[Path]:
    """Yield every allowed file under a folder.

    Never enters links or junctions (they could lead anywhere), blocked areas
    (secrets, system, Kairo itself) or huge program folders like node_modules.
    """
    folders_to_visit = [folder]
    while folders_to_visit:
        current = folders_to_visit.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue  # a folder we cannot read is skipped, not a crash
        for entry in entries:
            if entry.is_symlink() or entry.is_junction():
                continue
            path = Path(entry.path)
            if blocked_reason(path):
                continue
            if entry.is_dir():
                if entry.name.lower() not in SKIP_FOLDERS:
                    folders_to_visit.append(path)
            elif entry.is_file():
                yield path


def _search_result(results: list[dict[str, Any]], total_found: int, stopped_early: bool) -> dict[str, Any]:
    """The search answer: up to `limit` files, plus the exact count of ALL matches.

    stopped_early means time ran out, so total_found is only a minimum.
    """
    answer: dict[str, Any] = {
        "results": _sorted(results),
        "total_found": total_found,
        "truncated": total_found > len(results),
        "stopped_early": stopped_early,
    }
    if stopped_early:
        answer["note"] = (
            f"Stopped after {MAX_SEARCH_SECONDS} seconds, so total_found is only a minimum. "
            "Search a smaller folder for an exact count."
        )
    return answer


def _matches(file: Path, name_part: str, extension: str, newer_than: datetime | None) -> bool:
    """True if the file passes every filter that was given."""
    if name_part and name_part not in file.name.lower():
        return False
    if extension and file.suffix.lower() != extension:
        return False
    if newer_than and datetime.fromtimestamp(file.stat().st_mtime) < newer_than:
        return False
    return True


def _sorted(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort results by path, so the same search always gives the same order."""
    return sorted(results, key=lambda item: item["path"].lower())
