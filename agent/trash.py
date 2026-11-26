"""Kairo's "delete": Kairo never erases a file itself (D-24).

Layer 3 (safety). What happens when Kairo deletes something:
1. The same gate as every tool (check_path with WRITE_ROOTS), and never a whole allowed folder.
2. The Windows Recycle Bin, if it can SAFELY keep the item: a normal fixed drive, its bin
   is not set to "delete immediately", and the item is smaller than the bin's size limit.
   (Windows does not refuse what does not fit: it silently deletes it for good. See DEVLOG.)
   I can restore it myself from the Recycle Bin, like any file I delete.
3. Otherwise Kairo's own trash, %LOCALAPPDATA%\\Kairo\\Trash (outside the kairo folder, never
   on GitHub), where it is removed for good after TRASH_KEEP_HOURS (24 hours).
Every delete is written to the undo journal, and undo() puts the item back.
Tests: T-01 to T-17 in TEST_CASES.md. Tests never use the real Recycle Bin (tests/conftest.py).
"""

import ctypes
import os
import secrets
import shutil
import struct
import subprocess
import time
import winreg
from ctypes import wintypes
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from agent import journal
from agent.activity_log import log_event
from config import TRASH_KEEP_HOURS, WRITE_ROOTS
from servers.path_safety import check_path

DRIVE_FIXED = 3  # Windows drive types: 2 = removable (USB stick), 3 = fixed, 4 = network, 5 = CD
FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040        # "allow undo" = send to the Recycle Bin instead of deleting
FOF_NOERRORUI = 0x0400
FOF_WANTNUKEWARNING = 0x4000  # if Windows would delete for good anyway, ask instead of doing it silently
RECYCLE_FLAGS = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT | FOF_WANTNUKEWARNING
BIN_SETTINGS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"
FILETIME_TO_UNIX = 116_444_736_000_000_000  # Windows counts 100-nanosecond steps from 1601, Unix from 1970
STAMP_FORMAT = "%Y%m%d-%H%M%S"
NO_CONSOLE_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class TrashError(ValueError):
    """An expected problem, like deleting a whole allowed folder. The message is written for the model."""


# ---------- Delete and undo ----------


def delete(path: str, dry_run: bool = False, allowed_roots: list[Path] | None = None,
           now: datetime | None = None) -> dict[str, Any]:
    """Send a file or folder to the Recycle Bin (or Kairo's trash) and write it in the undo journal.

    dry_run=True changes nothing and only says where it would go, and why.
    """
    roots = WRITE_ROOTS if allowed_roots is None else allowed_roots
    full_path = check_path(path, roots)
    _refuse_whole_folders(full_path, roots)
    if not full_path.exists():
        raise TrashError(f"Not found: {full_path}")
    recyclable, why = can_recycle(full_path)
    place = "recycle_bin" if recyclable else "kairo_trash"
    plan: dict[str, Any] = {"path": str(full_path), "place": place, "why": why}
    if place == "kairo_trash":
        plan["kept_for_hours"] = TRASH_KEEP_HOURS
    if dry_run:
        return {"dry_run": True, **plan}

    purge_old_trash(now)
    new_path = _recycle(full_path) if recyclable else _move_to_kairo_trash(full_path, now)
    change_id = journal.record("delete", full_path, new_path, place, now)
    return {"dry_run": False, "change_id": change_id, **plan}


def undo(change_id: int | None = None, allowed_roots: list[Path] | None = None,
         now: datetime | None = None) -> dict[str, Any]:
    """Put a deleted item back where it was. Without a number: the newest delete not undone yet.

    It takes a journal number, never a path, so it can only ever move back what Kairo itself moved.
    """
    roots = WRITE_ROOTS if allowed_roots is None else allowed_roots
    change = _change_to_undo(change_id)
    check_path(str(change.old_path), roots)  # the old place must still be one Kairo may change
    if change.old_path.exists():
        raise TrashError(f"Cannot undo: something is already at {change.old_path}. Kairo never overwrites.")
    if not change.new_path.exists():
        raise TrashError(_gone_message(change))
    change.old_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(change.new_path), str(change.old_path))
    if change.place == "recycle_bin":
        _bin_info_file(change.new_path).unlink(missing_ok=True)  # so the Recycle Bin no longer lists it
    else:
        _remove_if_empty(change.new_path.parent)
    journal.mark_undone(change.id, now)
    return {"restored": str(change.old_path), "from": change.place, "change_id": change.id}


def purge_old_trash(now: datetime | None = None, folder: Path | None = None) -> int:
    """Remove for good what has been in Kairo's own trash longer than TRASH_KEEP_HOURS.

    Only touches folders Kairo made itself (named by time); anything else is left alone.
    `folder` is decided by the caller BEFORE starting a background thread (see DEVLOG).
    Returns how many items were removed. (Never touches the Windows Recycle Bin.)
    """
    folder = folder or trash_dir()
    if not folder.exists():
        return 0
    oldest_allowed = (now or datetime.now()) - timedelta(hours=TRASH_KEEP_HOURS)
    removed = 0
    for item in folder.iterdir():
        made = _stamp_time(item.name)
        if made is not None and made < oldest_allowed:
            removed += _remove_folder(item)
    if removed:
        log_event("trash", action="purged", count=removed, older_than_hours=TRASH_KEEP_HOURS)
    return removed


def trash_dir() -> Path:
    return journal.data_dir() / "Trash"


# ---------- Can the Recycle Bin safely keep it? ----------


def can_recycle(path: Path) -> tuple[bool, str]:
    """(True, why) if the Windows Recycle Bin can safely keep this, else (False, why not)."""
    drive = path.drive.upper()
    if drive_type(drive + "\\") != DRIVE_FIXED:
        return False, f"{drive} has no Recycle Bin (it is not a fixed drive, like a USB stick)"
    settings = bin_settings(drive + "\\")
    if settings is None:
        return False, f"Windows has no Recycle Bin settings for {drive} yet"
    limit_mb, delete_immediately = settings
    if delete_immediately:
        return False, f"the Recycle Bin on {drive} is set to delete files immediately"
    size_mb = size_of(path) / (1024 * 1024)
    if size_mb >= limit_mb:
        return False, f"it is {size_mb:,.0f} MB, bigger than the Recycle Bin's limit on {drive} ({limit_mb:,} MB)"
    return True, f"the Recycle Bin on {drive} can keep it"


def drive_type(root: str) -> int:
    """Windows' type for a drive like "C:\\" (see DRIVE_FIXED)."""
    return int(ctypes.windll.kernel32.GetDriveTypeW(root))


def bin_settings(root: str) -> tuple[int, bool] | None:
    """(size limit in MB, delete immediately?) of the Recycle Bin on a drive, read from the registry."""
    volume = ctypes.create_unicode_buffer(64)
    if not ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(root, volume, len(volume)):
        return None
    name = volume.value  # like \\?\Volume{f78ade3a-...}\
    guid = name[name.find("{"):name.find("}") + 1]
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{BIN_SETTINGS_KEY}\{guid}") as key:
            limit_mb = winreg.QueryValueEx(key, "MaxCapacity")[0]
            try:
                delete_immediately = winreg.QueryValueEx(key, "NukeOnDelete")[0]
            except FileNotFoundError:
                delete_immediately = 0
    except OSError:
        return None
    return int(limit_mb), bool(delete_immediately)


def size_of(path: Path) -> int:
    """Bytes in a file, or in everything inside a folder. Never follows links into other folders."""
    if not path.is_dir() or path.is_symlink() or path.is_junction():
        return path.lstat().st_size
    total = 0
    folders = [path]
    while folders:
        try:
            entries = list(os.scandir(folders.pop()))
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink() or entry.is_junction():
                continue
            if entry.is_dir():
                folders.append(Path(entry.path))
            else:
                total += entry.stat(follow_symlinks=False).st_size
    return total


# ---------- The Windows Recycle Bin ----------


class _FileOperation(ctypes.Structure):
    """Windows' SHFILEOPSTRUCTW: one request to the Windows shell (the code File Explorer uses)."""

    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def send_to_recycle_bin(path: Path) -> None:
    """Ask Windows to move one file or folder to the Recycle Bin, like pressing Delete in File Explorer."""
    operation = _FileOperation(wFunc=FO_DELETE, pFrom=str(path) + "\0", fFlags=RECYCLE_FLAGS)  # list ends with 2 zeros
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if result != 0 or operation.fAnyOperationsAborted:
        raise TrashError(f"Windows could not move {path.name} to the Recycle Bin (error {result}).")


def find_in_recycle_bin(original: Path, since: float) -> Path | None:
    """The Recycle Bin's copy of an item deleted after `since` (a Unix time), the newest one.

    For each deleted item, Windows keeps two files in X:\\$Recycle.Bin\\<my user id>\\:
    $Rxxxxxx.ext is the item itself; $Ixxxxxx.ext says where it came from and when.
    """
    newest: tuple[float, Path] | None = None
    for info_file in recycle_bin_folder(original.drive).glob("$I*"):
        try:
            deleted_from, deleted_at = read_bin_info(info_file.read_bytes())
        except (OSError, ValueError, struct.error):
            continue
        item = info_file.with_name("$R" + info_file.name[2:])
        if deleted_at >= since and _same_path(deleted_from, original) and item.exists():
            if newest is None or deleted_at > newest[0]:
                newest = (deleted_at, item)
    return newest[1] if newest else None


def read_bin_info(data: bytes) -> tuple[Path, float]:
    """Read a $I file: (where the item was, when it was deleted as a Unix time).

    Version 2 (Windows 10 and 11): version, size, time, path length, then the path.
    Version 1 (Windows Vista to 8.1): version, size, time, then the path in 520 bytes.
    """
    version, _size, filetime = struct.unpack_from("<qqq", data, 0)
    if version == 2:
        (length,) = struct.unpack_from("<i", data, 24)
        raw = data[28:28 + length * 2]
    elif version == 1:
        raw = data[24:24 + 520]
    else:
        raise ValueError(f"unknown Recycle Bin format {version}")
    path = raw.decode("utf-16-le").split("\0", 1)[0]
    return Path(path), (filetime - FILETIME_TO_UNIX) / 10_000_000


def recycle_bin_folder(drive: str) -> Path:
    """My own folder inside a drive's Recycle Bin, like C:\\$Recycle.Bin\\S-1-5-21-...-1001."""
    return Path(f"{drive}\\$Recycle.Bin") / user_sid()


@lru_cache(maxsize=1)
def user_sid() -> str:
    """My Windows user id, like S-1-5-21-...-1001 (asked once from Windows' own whoami)."""
    output = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True,
                            check=True, creationflags=NO_CONSOLE_WINDOW).stdout
    return output.strip().split(",")[-1].strip('"')


# ---------- Helpers ----------


def _recycle(path: Path) -> Path:
    """Send to the Recycle Bin, then find it there, so undo knows exactly which item is ours."""
    started = time.time() - 5  # a little earlier, in case the clocks differ slightly
    send_to_recycle_bin(path)
    found = find_in_recycle_bin(path, since=started)
    if found is None:
        raise TrashError(f"Windows says {path.name} went to the Recycle Bin, but Kairo cannot find it there. "
                         "Please check the Recycle Bin yourself.")
    return found


def _move_to_kairo_trash(path: Path, now: datetime | None) -> Path:
    """Move into its own folder in Kairo's trash, named by the time: Trash\\20261126-143005-a1b2c3\\notes.txt."""
    folder = trash_dir() / f"{(now or datetime.now()).strftime(STAMP_FORMAT)}-{secrets.token_hex(3)}"
    folder.mkdir(parents=True)
    target = folder / path.name
    shutil.move(str(path), str(target))  # to another drive: copies everything first, then removes the original
    return target


def _refuse_whole_folders(full_path: Path, roots: list[Path]) -> None:
    """Never delete an allowed folder itself (like the whole sandbox) or a whole drive."""
    if full_path.parent == full_path or any(full_path == root.resolve() for root in roots):
        raise TrashError(f"Refused: {full_path} is a whole allowed folder or drive. Kairo will not delete it.")


def _change_to_undo(change_id: int | None) -> journal.Change:
    if change_id is None:
        deletes = [change for change in journal.latest(limit=50) if change.action == "delete"]
        if not deletes:
            raise TrashError("There is nothing to undo.")
        return deletes[0]
    change = journal.get(change_id)
    if change is None:
        raise TrashError(f"There is no change number {change_id} in the undo journal.")
    if change.undone:
        raise TrashError(f"Change {change_id} was already undone.")
    if change.action != "delete":
        raise TrashError(f"Change {change_id} is a '{change.action}', which cannot be undone yet.")
    return change


def _gone_message(change: journal.Change) -> str:
    if change.place == "recycle_bin":
        return (f"Cannot undo: {change.old_path.name} is no longer in the Recycle Bin "
                "(it was restored from there, or the Recycle Bin was emptied).")
    return (f"Cannot undo: {change.old_path.name} is no longer in Kairo's trash "
            f"(items there are removed for good after {TRASH_KEEP_HOURS} hours).")


def _bin_info_file(item: Path) -> Path:
    """$RABC123.txt (the item) → $IABC123.txt (where it came from)."""
    return item.with_name("$I" + item.name[2:])


def _stamp_time(name: str) -> datetime | None:
    """The time in a Kairo trash folder name, or None if Kairo did not make that folder."""
    try:
        return datetime.strptime(name[:15], STAMP_FORMAT)
    except ValueError:
        return None


def _remove_folder(folder: Path, attempts: int = 3) -> bool:
    """Remove a folder and everything in it. Windows sometimes locks a file for a moment
    (antivirus scanning it), so try a few times before leaving it for the next clean-up."""
    for attempt in range(attempts):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return True
        time.sleep(0.2 * (attempt + 1))
    return False


def _remove_if_empty(folder: Path) -> None:
    try:
        folder.rmdir()
    except OSError:
        pass


def _same_path(first: Path, second: Path) -> bool:
    return os.path.normcase(str(first)) == os.path.normcase(str(second))
