"""Kairo's WRITE file changes: move, rename and new folders, every one undoable (D-32).

Layer 3 (safety). A call is PLANNED in full first and nothing changes, so one bad item means
nothing happens at all. Then the plan either runs at once or waits for me:
- At once (WRITE, no asking): every path is on my Desktop or in the sandbox (WRITE_ROOTS, D-27),
  and this question changes at most BULK_LIMIT things without asking (the bulk limit).
- Otherwise ONE approval ticket with the full plan (agent/approvals.py, D-25). With my OK it may
  reach anywhere READ can look (the approval zone), like delete.
Never overwrites: a taken name becomes "a (1).txt". The same guards as delete (agent/trash.py):
never a link, a whole drive, one of Windows' main folders, a Windows system file, or anything
that holds Kairo. Every change goes into the undo journal; agent/undo.py puts it back.
Tests: F-MV, F-RN, F-CF and BL in TEST_CASES.md.
"""

import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from agent import journal, killswitch, trash
from config import BULK_LIMIT, WRITE_ROOTS
from servers.path_safety import check_path

MAX_ITEMS = 1_000  # moves in one call; every one is listed on the card
RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)), *(f"LPT{n}" for n in range(1, 10))}
BAD_CHARACTERS = set('<>:"/\\|?*') | {chr(code) for code in range(32)}
OTHER_DRIVE = 17  # Windows' error "not the same device": moving to another drive means copying
STOPPED = trash.STOPPED


class MoveError(ValueError):
    """An expected problem, like a missing file or a bad name. The message is written for the model."""


# ---------- Planning: checks everything, changes nothing ----------
# A plan is {"folders": [new folders, outermost first], "items": [{"action", "path", "to", "kind",
# "size_bytes", ("files")}]}. It is what the card shows and what approve() compares again (D-25).


def plan_moves(moves: list[dict[str, Any]], create_folders: bool = False,
               allowed_roots: list[Path] | None = None) -> dict[str, Any]:
    """Plan moving each {"path": ..., "to": folder}. Taken names get a number; nothing is overwritten."""
    roots = _roots(allowed_roots)
    if not isinstance(moves, list) or not moves:
        raise MoveError("Give at least one move, like {\"path\": \"notes.txt\", \"to\": \"Docs\"}.")
    if len(moves) > MAX_ITEMS:
        raise MoveError(f"At most {MAX_ITEMS:,} moves in one call.")
    new_folders: list[Path] = []
    names_taken: dict[str, set[str]] = {}  # per destination folder: names already planned in this call
    sources: set[str] = set()
    items = []
    for move in moves:
        if not isinstance(move, dict):
            raise MoveError("Each move must look like {\"path\": \"notes.txt\", \"to\": \"Docs\"}.")
        source = _source(move.get("path"), roots)
        if os.path.normcase(str(source)) in sources:
            raise MoveError(f"{source} is in the list twice.")
        sources.add(os.path.normcase(str(source)))
        folder = _destination(move.get("to"), roots, create_folders, new_folders)
        if source.is_dir() and folder.is_relative_to(source):
            raise MoveError(f"Cannot move {source.name} into itself.")
        if source.parent == folder:
            raise MoveError(f"{source.name} is already in {folder}.")
        target = _free_name(folder, source, names_taken)
        check_path(str(target), roots)
        items.append(_item("move", source, target))
    _refuse_nested(items)
    return {"folders": [str(folder) for folder in new_folders], "items": items}


def plan_rename(path: str, new_name: str, allowed_roots: list[Path] | None = None) -> dict[str, Any]:
    """Plan giving one file or folder a new name in the same folder. A taken name is refused."""
    roots = _roots(allowed_roots)
    source = _source(path, roots)
    check_name(new_name)
    target = source.with_name(new_name)
    if target.name == source.name:
        raise MoveError(f"{source.name} already has that name.")
    check_path(str(target), roots)
    if target.exists() and not _same_item(source, target):  # "a.txt" -> "A.txt" is the same file: allowed
        raise MoveError(f"{new_name} already exists in {source.parent}. Kairo never overwrites.")
    return {"folders": [], "items": [_item("rename", source, target)]}


def plan_new_folder(path: str, allowed_roots: list[Path] | None = None) -> dict[str, Any]:
    """Plan making a folder, and any missing folders around it."""
    roots = _roots(allowed_roots)
    if not isinstance(path, str) or not path.strip():
        raise MoveError("Give the folder to make, like \"Projects\".")
    folder = check_path(path, roots)
    if folder.exists():
        raise MoveError(f"{folder} already exists." if folder.is_dir() else f"A file called {folder.name} is already there.")
    new_folders: list[Path] = []
    _plan_new_folders(folder, roots, new_folders)
    return {"folders": [str(new) for new in new_folders], "items": []}


def approval_reason(plan: dict[str, Any], request: str, write_roots: list[Path] | None = None) -> str | None:
    """None if the plan may run at once (WRITE). Otherwise why it needs my OK on a card."""
    zone = [Path(root).resolve() for root in (WRITE_ROOTS if write_roots is None else write_roots)]
    for path in [*plan["folders"], *(place for item in plan["items"] for place in (item["path"], item["to"]))]:
        if not any(Path(path).is_relative_to(root) for root in zone):
            return f"{path} is outside your Desktop and the sandbox, so it needs your OK"
    changes = count_changes(plan)
    already = journal.count_for_request(request)
    if already + changes > BULK_LIMIT:
        return (f"the bulk limit: this question would change {already + changes} things without asking, "
                f"and the limit is {BULK_LIMIT}, so it needs your OK with the full list")
    return None


def count_changes(plan: dict[str, Any]) -> int:
    """Each move, rename and new folder is one change (one row in the undo journal)."""
    return len(plan["folders"]) + len(plan["items"])


# ---------- Doing it ----------


def run(plan: dict[str, Any], approval: int | None = None, request: str | None = None,
        allowed_roots: list[Path] | None = None) -> dict[str, Any]:
    """Make the new folders, then move or rename each item, and journal every change.

    Each item is checked again first (still allowed, still there, its new name still free), so
    nothing is ever overwritten. One that fails never stops the others; the kill switch does (D-31).
    """
    roots = _roots(allowed_roots)
    started = datetime.now()
    rows: list[tuple[str, Path, Path, str]] = []
    failed: list[dict[str, str]] = []
    try:
        for folder in map(Path, plan["folders"]):
            if killswitch.stopped_since(started):
                failed.append({"path": str(folder), "error": STOPPED})
            elif not folder.exists():  # made by someone else meanwhile: fine, but not Kairo's to undo
                check_path(str(folder), roots)
                folder.mkdir()
                rows.append(("create_folder", folder, folder, "created"))
        for item in plan["items"]:
            if killswitch.stopped_since(started):
                failed.append({"path": item["path"], "error": STOPPED})
                continue
            source, target = Path(item["path"]), Path(item["to"])
            try:
                _check_still_free(source, target, roots)
                move(source, target)
            except (ValueError, OSError) as error:
                failed.append({"path": item["path"], "error": str(error)})
            else:
                rows.append((item["action"], source, target, "moved"))
    finally:  # whatever happens, every change that was made is in the journal, so it can be undone
        ids = journal.record_many(rows, approval=approval, request=request)
    return _result(rows, ids, failed)


def move(source: Path, target: Path) -> None:
    """Move or rename. On the same drive Windows only changes the name (instant, safe). To another
    drive it must copy, then remove the original (shutil.move)."""
    try:
        os.rename(source, target)
    except OSError as error:
        if getattr(error, "winerror", None) != OTHER_DRIVE:
            raise
        shutil.move(str(source), str(target))


# ---------- Undo (called by agent/undo.py) ----------


def move_back(change: journal.Change, roots: list[Path]) -> None:
    """Put a moved or renamed item back where it was. Never overwrites anything."""
    check_path(str(change.old_path), roots)
    if change.old_path.exists() and not _same_item(change.new_path, change.old_path):
        raise MoveError(f"Cannot undo: something is already at {change.old_path}. Kairo never overwrites.")
    if not change.new_path.exists():
        raise MoveError(f"Cannot undo: {change.new_path.name} is no longer at {change.new_path}.")
    change.old_path.parent.mkdir(parents=True, exist_ok=True)
    move(change.new_path, change.old_path)


def remove_new_folder(change: journal.Change, roots: list[Path]) -> None:
    """Undo a new folder: remove it, but only while it is empty. Undo never deletes my files."""
    check_path(str(change.old_path), roots)
    if not change.old_path.is_dir():
        raise MoveError(f"Cannot undo: the folder {change.old_path} is already gone.")
    if any(change.old_path.iterdir()):
        raise MoveError(f"Cannot undo: the folder {change.old_path} is not empty any more, and undo never "
                        "deletes your files. Move or delete what is inside first.")
    change.old_path.rmdir()


# ---------- Names ----------


def check_name(name: str) -> None:
    """Refuse a name Windows cannot use, or that could point somewhere else."""
    if not isinstance(name, str) or not name.strip():
        raise MoveError("The new name is empty.")
    if name in (".", ".."):
        raise MoveError(f'"{name}" is not a name.')
    bad = sorted({character for character in name if character in BAD_CHARACTERS})
    if bad:
        shown = " ".join(repr(character) if ord(character) < 32 else character for character in bad)
        raise MoveError(f'"{name}" has characters Windows does not allow in a name: {shown}')
    if name != name.rstrip(". "):
        raise MoveError(f'"{name}" ends with a dot or a space, which Windows removes. Choose another name.')
    if name.split(".")[0].upper() in RESERVED_NAMES:
        raise MoveError(f'"{name}" is a name Windows keeps for itself. Choose another name.')
    if len(name) > 255:
        raise MoveError("The new name is longer than 255 characters.")


# ---------- Helpers ----------


def _roots(allowed_roots: list[Path] | None) -> list[Path]:
    """The approval zone, the same as delete's (D-27). Tests give their own."""
    return trash.APPROVAL_ROOTS if allowed_roots is None else allowed_roots


def _source(path: Any, roots: list[Path]) -> Path:
    """An existing item that may be moved: the same gate and guards as delete."""
    if not isinstance(path, str) or not path.strip():
        raise MoveError("Each move needs a \"path\": the file or folder to move.")
    full_path = check_path(path, roots)
    trash.refuse_links(path, roots, verb="move")
    if not full_path.exists():
        raise MoveError(f"Not found: {full_path}")
    trash.refuse_too_much(full_path, roots, verb="move")
    trash.refuse_windows_files(full_path, verb="move")
    trash.refuse_installed_apps(full_path, verb="move")  # a moved app folder breaks the app too (D-35)
    return full_path


def _destination(to: Any, roots: list[Path], create_folders: bool, new_folders: list[Path]) -> Path:
    """The folder to move into. A missing one is an error (D-05), unless create_folders is true."""
    if not isinstance(to, str) or not to.strip():
        raise MoveError("Each move needs a \"to\": the folder to move it into.")
    folder = check_path(to, roots)
    if folder.exists():
        if not folder.is_dir():
            raise MoveError(f"Not a folder: {folder}")
        return folder
    if not create_folders:
        raise MoveError(f"Folder not found: {folder}. To make it, call again with create_folders=true.")
    _plan_new_folders(folder, roots, new_folders)
    return folder


def _plan_new_folders(folder: Path, roots: list[Path], new_folders: list[Path]) -> None:
    """Add the folder and every missing folder above it to the plan, outermost first."""
    missing = []
    while not folder.exists():
        if folder.parent == folder:
            raise MoveError(f"The drive {folder} does not exist.")
        missing.append(folder)
        folder = folder.parent
    if not folder.is_dir():
        raise MoveError(f"Not a folder: {folder}")
    planned = {os.path.normcase(str(new)) for new in new_folders}
    for new in reversed(missing):
        check_name(new.name)
        check_path(str(new), roots)
        if os.path.normcase(str(new)) not in planned:
            new_folders.append(new)


def _free_name(folder: Path, source: Path, names_taken: dict[str, set[str]]) -> Path:
    """The first free name in the folder: "a.txt", else "a (1).txt", "a (2).txt"... Never overwrites."""
    taken = names_taken.setdefault(os.path.normcase(str(folder)), set())
    stem, suffix = (source.name, "") if source.is_dir() else (source.stem, source.suffix)
    name, number = source.name, 0
    while os.path.normcase(name) in taken or (folder / name).exists():
        number += 1
        name = f"{stem} ({number}){suffix}"
    taken.add(os.path.normcase(name))
    return folder / name


def _item(action: str, source: Path, target: Path) -> dict[str, Any]:
    """One line of the plan. Folders also say how many files they hold, for the card."""
    files, size = trash.measure(source)
    item: dict[str, Any] = {"action": action, "path": str(source), "to": str(target),
                            "kind": "folder" if source.is_dir() else "file", "size_bytes": size}
    if item["kind"] == "folder":
        item["files"] = files
    return item


def _refuse_nested(items: list[dict[str, Any]]) -> None:
    """A file inside a folder that is also being moved would be moved twice."""
    sources = {os.path.normcase(item["path"]): item["path"] for item in items}
    for item in items:
        for parent in Path(item["path"]).parents:
            outer = sources.get(os.path.normcase(str(parent)))
            if outer:
                raise MoveError(f"{item['path']} is inside {outer}, which is also being moved. Leave one out.")


def _check_still_free(source: Path, target: Path, roots: list[Path]) -> None:
    """Just before moving: both places still allowed, the item still there, its new name still free."""
    check_path(str(source), roots)
    check_path(str(target), roots)
    if not source.exists():
        raise MoveError(f"Not found any more: {source}")
    if target.exists() and not _same_item(source, target):
        raise MoveError(f"Something new is already at {target}. Kairo never overwrites.")


def _same_item(first: Path, second: Path) -> bool:
    """True when two paths are the same file or folder ("a.txt" and "A.txt" on Windows)."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def _result(rows: list[tuple[str, Path, Path, str]], ids: list[int], failed: list[dict[str, str]]) -> dict[str, Any]:
    """What happened, with the undo number of every change."""
    done = [{"action": action, "path": str(old), "to": str(new), "change_id": number}
            for (action, old, new, _place), number in zip(rows, ids) if action != "create_folder"]
    folders = [{"path": str(old), "change_id": number}
               for (action, old, _new, _place), number in zip(rows, ids) if action == "create_folder"]
    return {"done": done, "new_folders": folders, "failed": failed}
