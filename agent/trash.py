"""Kairo's "delete": Kairo never erases a file itself (D-24).

Layer 3 (safety). What happens when Kairo deletes something (always after my approval, D-25):
1. The same gate as every tool: check_path with APPROVAL_ROOTS (anywhere READ can look, minus
   the blocked areas, D-27). Never a whole drive or allowed folder, never one of Windows' main
   folders itself (home, Desktop, Documents, Downloads...: what is INSIDE them is fine), never a
   Windows system file, never a link (it would delete what the link points to), and never a
   folder that holds part of Kairo or a folder I blocked, and never the folder an installed app
   runs from (D-35: the app would break, and Windows refuses while it runs).
2. The Windows Recycle Bin, if it can SAFELY keep the item: a normal fixed drive, its bin
   is not set to "delete immediately", and the item is smaller than the bin's size limit.
   (Windows does not refuse what does not fit: it silently deletes it for good. See DEVLOG.)
   I can restore it myself from the Recycle Bin, like any file I delete.
3. Otherwise Kairo's own trash, %LOCALAPPDATA%\\Kairo\\Trash (outside the kairo folder, never
   on GitHub), where it is removed for good after TRASH_KEEP_HOURS (24 hours). From another
   drive that means copying it first, so it is refused if the copy would leave C: too full.
Every delete is written to the undo journal; agent/undo.py puts items back (restore_deleted).
delete_many() does the same for thousands of items at once, fast (D-28).
The guards (refuse_links, refuse_too_much, refuse_windows_files, refuse_installed_apps) are shared
with moves (D-32).
Tests: T-01 to T-35 in TEST_CASES.md. Tests never use the real Recycle Bin (tests/conftest.py).
"""

import ctypes
import os
import secrets
import shutil
import stat
import struct
import subprocess
import time
import uuid
import winreg
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from agent import installed_apps, journal, killswitch
from agent.activity_log import log_event
from config import APPROVAL_ROOTS, EXTRA_BLOCKED, PROJECT_ROOT, TRASH_KEEP_HOURS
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

# Windows' main folders for me (its "known folders"). Kairo may delete what is inside them,
# never the folder itself. Asked from Windows, so a Documents moved to OneDrive or D: counts too.
MAIN_FOLDERS = {
    "Profile": "5E6C858F-0E22-4760-9AFE-EA3317B67173",  # my home folder, C:\Users\Acer
    "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "Downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "Music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "OneDrive": "A52BBA46-E9E1-435F-B3D9-28DAA648C0F6",
}

# Moving into Kairo's trash from another drive copies everything first. Keep this much free.
KAIRO_TRASH_SPARE_BYTES = 2 * 1024**3

# delete_many() hands the Recycle Bin this many items per Windows call (D-28).
RECYCLE_GROUP = 500

# How many Recycle Bin info files are read at the same time (see recycle_bin_items).
BIN_READERS = 16

STOPPED = "stopped by the kill switch before Kairo got to it, so it was not touched"


class TrashError(ValueError):
    """An expected problem, like deleting a whole allowed folder. The message is written for the model."""


# ---------- Delete ----------


def delete(path: str, dry_run: bool = False, allowed_roots: list[Path] | None = None,
           now: datetime | None = None) -> dict[str, Any]:
    """Send a file or folder to the Recycle Bin (or Kairo's trash) and write it in the undo journal.

    dry_run=True changes nothing and only says where it would go, and why.
    """
    roots = APPROVAL_ROOTS if allowed_roots is None else allowed_roots
    full_path = check_path(path, roots)
    refuse_links(path, roots)
    refuse_too_much(full_path, roots)
    if not full_path.exists():
        raise TrashError(f"Not found: {full_path}")
    refuse_windows_files(full_path)
    refuse_installed_apps(full_path)
    files, size = measure(full_path)
    recyclable, why = can_recycle(full_path, size)
    if not recyclable:
        _check_room_in_kairo_trash(full_path, size)
    place = "recycle_bin" if recyclable else "kairo_trash"
    kind = "folder" if full_path.is_dir() else "file"
    plan: dict[str, Any] = {"path": str(full_path), "kind": kind, "size_bytes": size, "place": place, "why": why}
    if kind == "folder":
        plan["files"] = files  # so I see how much a folder holds before I approve (D-25)
    if place == "kairo_trash":
        plan["kept_for_hours"] = TRASH_KEEP_HOURS
    if dry_run:
        return {"dry_run": True, **plan}

    purge_old_trash(now)
    new_path = _recycle(full_path) if recyclable else _move_to_kairo_trash(full_path, now)
    change_id = journal.record("delete", full_path, new_path, place, now)
    return {"dry_run": False, "change_id": change_id, **plan}


def delete_many(paths: list[str], allowed_roots: list[Path] | None = None, now: datetime | None = None,
                approval: int | None = None) -> dict[str, Any]:
    """Delete many items with the same checks as delete(), but fast (D-28): the Recycle Bin gets them
    in groups (one Windows call per group, like selecting them all in File Explorer), Kairo looks in
    the bin once per group, and the journal writes them all at once. One failure never stops the rest.
    The kill switch does (D-31): after a press, no new group starts, and the rest is reported."""
    started = datetime.now()
    plans, failed = [], []
    for path in paths:
        try:
            plans.append(delete(path, dry_run=True, allowed_roots=allowed_roots))
        except (ValueError, OSError) as error:  # gone, refused, or unreadable since the plan was made
            failed.append({"path": path, "error": str(error)})
    purge_old_trash(now)
    moved: list[tuple[Path, Path, str]] = []
    known: dict[str, tuple[Path, float] | None] = {}  # Recycle Bin info files already read
    for group in _recycle_groups([plan for plan in plans if plan["place"] == "recycle_bin"]):
        if killswitch.stopped_since(started):
            failed += [{"path": plan["path"], "error": STOPPED} for plan in group]
            continue
        moved += _recycle_group(group, failed, known)
    for plan in (plan for plan in plans if plan["place"] == "kairo_trash"):
        if killswitch.stopped_since(started):
            failed.append({"path": plan["path"], "error": STOPPED})
            continue
        try:
            moved.append((Path(plan["path"]), _move_to_kairo_trash(Path(plan["path"]), now), "kairo_trash"))
        except OSError as error:
            failed.append({"path": plan["path"], "error": str(error)})
    ids = journal.record_many([("delete", old, new, place) for old, new, place in moved], now, approval)
    done = [{"path": str(old), "place": place, "change_id": number} for (old, _new, place), number in zip(moved, ids)]
    return {"done": done, "failed": failed}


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


def can_recycle(path: Path, size_bytes: int | None = None) -> tuple[bool, str]:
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
    size_mb = (size_of(path) if size_bytes is None else size_bytes) / (1024 * 1024)
    if size_mb >= limit_mb:
        return False, f"it is {size_mb:,.0f} MB, bigger than the Recycle Bin's limit on {drive} ({limit_mb:,} MB)"
    return True, f"the Recycle Bin on {drive} can keep it"


def drive_type(root: str) -> int:
    """Windows' type for a drive like "C:\\" (see DRIVE_FIXED)."""
    return int(ctypes.windll.kernel32.GetDriveTypeW(root))


def free_bytes(root: str) -> int:
    """Free space on a drive like "C:\\"."""
    return shutil.disk_usage(root).free


@lru_cache(maxsize=1)
def main_folders() -> frozenset[str]:
    """Windows' main folders for me (see MAIN_FOLDERS), wherever they really are. Lowercase, so a
    path in other letter case still matches (Windows ignores case)."""
    folders = {Path.home(), *(Path.home() / name for name in MAIN_FOLDERS if name != "Profile")}
    folders |= {found for guid in MAIN_FOLDERS.values() if (found := known_folder(guid))}
    return frozenset(os.path.normcase(str(folder.resolve())) for folder in folders)


def known_folder(guid: str) -> Path | None:
    """Where Windows keeps one of my main folders (SHGetKnownFolderPath), or None."""
    folder_id = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(guid).bytes_le)
    found = ctypes.c_wchar_p()
    result = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(found))
    path = Path(found.value) if result == 0 and found.value else None
    ctypes.windll.ole32.CoTaskMemFree(found)  # Windows says: always free it, found or not
    return path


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
    return measure(path)[1]


def measure(path: Path) -> tuple[int, int]:
    """(number of files, bytes) in a file or in everything inside a folder. Never follows links."""
    if not path.is_dir() or path.is_symlink() or path.is_junction():
        return 1, path.lstat().st_size
    files = total = 0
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
                files += 1
                total += entry.stat(follow_symlinks=False).st_size
    return files, total


# ---------- The Windows Recycle Bin ----------


class _FileOperation(ctypes.Structure):
    """Windows' SHFILEOPSTRUCTW: one request to the Windows shell (the code File Explorer uses)."""

    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def send_to_recycle_bin(paths: list[Path]) -> None:
    """Ask Windows to move files or folders to the Recycle Bin in ONE call, like selecting them all
    in File Explorer and pressing Delete. Some may still move if the call fails: callers check."""
    names = "".join(str(path) + "\0" for path in paths)  # a list of names; ctypes adds the final zero
    operation = _FileOperation(wFunc=FO_DELETE, pFrom=names, fFlags=RECYCLE_FLAGS)
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if result != 0 or operation.fAnyOperationsAborted:
        what = paths[0].name if len(paths) == 1 else f"all {len(paths)} items"
        raise TrashError(f"Windows could not move {what} to the Recycle Bin (error {result}).")


def find_in_recycle_bin(original: Path, since: float) -> Path | None:
    """The Recycle Bin's copy of an item deleted after `since` (a Unix time), the newest one."""
    return recycle_bin_items(original.drive, since).get(os.path.normcase(str(original)))


def recycle_bin_items(drive: str, since: float,
                      known: dict[str, tuple[Path, float] | None] | None = None) -> dict[str, Path]:
    """Everything deleted to a drive's Recycle Bin after `since` (a Unix time): {original path: item}.
    `known` remembers info files already read, so the next group of a big delete never reads them again.

    For each deleted item, Windows keeps two files in X:\\$Recycle.Bin\\<my user id>\\:
    $Rxxxxxx.ext is the item itself; $Ixxxxxx.ext says where it came from and when.
    ONE look at the bin for a whole group (D-28): looking again for every file got slower and
    slower as the bin filled up. Info files older than `since` are skipped without being opened,
    and the fresh ones are read BIN_READERS at a time: Windows' antivirus checks each new info
    file on its first open (measured: about 20 ms each one by one, about 2 ms each 16 at a time).
    """
    known = {} if known is None else known
    try:
        entries = list(os.scandir(recycle_bin_folder(drive)))
    except OSError:
        return {}
    fresh = [entry.path for entry in entries
             if entry.name.startswith("$I") and entry.path not in known and _changed_since(entry, since)]
    with ThreadPoolExecutor(max_workers=BIN_READERS) as pool:
        known.update(zip(fresh, pool.map(_read_info, map(Path, fresh)), strict=True))
    newest: dict[str, tuple[float, Path]] = {}
    for info_path, info in known.items():
        if info is None:
            continue
        deleted_from, deleted_at = info
        item = Path(info_path).with_name("$R" + Path(info_path).name[2:])
        key = os.path.normcase(str(deleted_from))
        if deleted_at >= since and item.exists() and (key not in newest or deleted_at > newest[key][0]):
            newest[key] = (deleted_at, item)
    return {key: item for key, (_when, item) in newest.items()}


def _changed_since(entry: os.DirEntry[str], since: float) -> bool:
    try:
        return entry.stat().st_mtime >= since
    except OSError:
        return False


def _read_info(info_file: Path) -> tuple[Path, float] | None:
    """One $I file, or None if it cannot be read (it is then simply not ours)."""
    try:
        return read_bin_info(info_file.read_bytes())
    except (OSError, ValueError, struct.error):
        return None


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
    send_to_recycle_bin([path])
    found = find_in_recycle_bin(path, since=started)
    if found is None:
        raise TrashError(f"Windows says {path.name} went to the Recycle Bin, but Kairo cannot find it there. "
                         "Please check the Recycle Bin yourself.")
    return found


def _recycle_groups(plans: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Groups of at most RECYCLE_GROUP items, each on one drive (each drive has its own Recycle Bin)."""
    by_drive: dict[str, list[dict[str, Any]]] = {}
    for plan in plans:
        by_drive.setdefault(Path(plan["path"]).drive.upper(), []).append(plan)
    return [items[start:start + RECYCLE_GROUP] for items in by_drive.values()
            for start in range(0, len(items), RECYCLE_GROUP)]


def _recycle_group(group: list[dict[str, Any]], failed: list[dict[str, Any]],
                   known: dict[str, tuple[Path, float] | None]) -> list[tuple[Path, Path, str]]:
    """Send one group to the Recycle Bin in one call, then find each item there with ONE look.
    What Windows did not move is added to `failed`; the rest is returned as (old, new, place)."""
    originals = [Path(plan["path"]) for plan in group]
    started = time.time() - 5
    problem = ""
    try:
        send_to_recycle_bin(originals)
    except TrashError as error:  # some items may still have moved: check each one below
        problem = str(error)
    found = recycle_bin_items(originals[0].drive, since=started, known=known)
    moved = []
    for original in originals:
        item = found.get(os.path.normcase(str(original)))
        if item is not None:
            moved.append((original, item, "recycle_bin"))
        elif original.exists():
            failed.append({"path": str(original), "error": problem or "Windows did not move it to the Recycle Bin."})
        else:
            failed.append({"path": str(original), "error": "Windows moved it, but Kairo cannot find it in the "
                                                           "Recycle Bin. Please check the Recycle Bin yourself."})
    return moved


def restore_deleted(change: journal.Change, roots: list[Path]) -> None:
    """Move one deleted item back to exactly where it was. Never overwrites anything (agent/undo.py)."""
    check_path(str(change.old_path), roots)  # the old place must still be one Kairo may change
    if change.old_path.exists():
        raise TrashError(f"Cannot undo: something is already at {change.old_path}. Kairo never overwrites.")
    if not change.new_path.exists():
        raise TrashError(gone_message(change))
    change.old_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(change.new_path), str(change.old_path))
    if change.place == "recycle_bin":
        _bin_info_file(change.new_path).unlink(missing_ok=True)  # so the Recycle Bin no longer lists it
    else:
        _remove_if_empty(change.new_path.parent)


def _move_to_kairo_trash(path: Path, now: datetime | None) -> Path:
    """Move into its own folder in Kairo's trash, named by the time: Trash\\20261126-143005-a1b2c3\\notes.txt."""
    folder = trash_dir() / f"{(now or datetime.now()).strftime(STAMP_FORMAT)}-{secrets.token_hex(3)}"
    folder.mkdir(parents=True)
    target = folder / path.name
    shutil.move(str(path), str(target))  # to another drive: copies everything first, then removes the original
    return target


def refuse_too_much(full_path: Path, roots: list[Path], verb: str = "delete") -> None:
    """Never a whole drive or allowed folder; never a folder that holds part of Kairo (Kairo's folder
    sits on my Desktop, D-26) or a folder I blocked; never one of Windows' main folders itself (D-27).
    verb: "delete" or "move", for the message."""
    if full_path.parent == full_path or any(full_path == _resolved(str(root)) for root in roots):
        raise TrashError(f"Refused: {full_path} is a whole allowed folder or drive. Kairo will not {verb} it.")
    for part in (PROJECT_ROOT, journal.data_dir()):
        if _resolved(str(part)).is_relative_to(full_path):
            raise TrashError(f"Refused: {full_path} holds part of Kairo ({part}). Kairo will not {verb} it.")
    for blocked in EXTRA_BLOCKED:
        if _resolved(str(blocked)).is_relative_to(full_path):
            raise TrashError(f"Refused: {full_path} holds {blocked}, which you blocked in config.py.")
    if os.path.normcase(str(full_path)) in main_folders():
        raise TrashError(f"Refused: {full_path} is one of your main Windows folders. Kairo can {verb} "
                         "what is inside it, never the folder itself.")


@lru_cache(maxsize=32)
def _resolved(folder: str) -> Path:
    """A folder's real full path, worked out once. A big delete asks for Kairo's own folders for
    every item: resolving them each time cost 3 of 21 seconds for 990 files (D-28)."""
    return Path(folder).resolve()


def refuse_links(path: str, roots: list[Path], verb: str = "delete") -> None:
    """Never delete or move a link (a symlink or junction, like "My Music" inside Documents). check_path
    follows links to where they point, so Kairo would change the FOLDER IT POINTS TO, not the link."""
    given = Path(path)
    candidate = given if given.is_absolute() else roots[0] / given
    if candidate.is_symlink() or candidate.is_junction():
        raise TrashError(f"Refused: {candidate} is a link to {candidate.resolve()}. Kairo does not {verb} links, "
                         f"because that would {verb} the folder the link points to.")


def refuse_windows_files(full_path: Path, verb: str = "delete") -> None:
    """Never a file or folder Windows marks as its own (the "system" mark: desktop.ini, pagefile.sys...)."""
    if os.stat(full_path, follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_SYSTEM:
        raise TrashError(f"Refused: {full_path} is a Windows system file. Kairo will not {verb} it.")


def refuse_installed_apps(full_path: Path, verb: str = "delete") -> None:
    """Never the folder an installed app runs from, anything inside it, or a folder that holds it (D-35).
    The app would break, and Windows refuses while it runs: it only said "error 124" (see DEVLOG)."""
    app = installed_apps.app_holding(full_path, installed_apps.installed_apps(), _too_general_for_apps())
    if app is None:
        return
    name = installed_apps.readable_name(app)
    here, folder = os.path.normcase(str(full_path)).rstrip("\\"), os.path.normcase(str(app.folder)).rstrip("\\")
    relation = "is the folder of" if here == folder else "is part of" if here.startswith(folder) else "holds"
    kairo_can = "" if app.package else " (or Kairo's uninstall_app, after the user's card)"  # not Store apps (D-55)
    raise TrashError(f"Refused: {full_path} {relation} {name}, an installed app ({app.folder}). Kairo will not "
                     f"{verb} it: the app would break, and Windows refuses while the app runs. Uninstall it "
                     f"first: Settings → Apps → Installed apps → {name} → Uninstall{kairo_can}. Then ask again.")


def _too_general_for_apps() -> set[str]:
    """Folders a junk app entry may name (one on my laptop says C:\\Windows\\System32): they never count,
    or one bad entry would block everything in them. Windows' main folders, Program Files, AppData..."""
    general = set(main_folders())
    for variable, inside in [("ProgramFiles", ""), ("ProgramFiles(x86)", ""), ("ProgramData", ""),
                             ("SystemRoot", ""), ("SystemRoot", "System32"), ("APPDATA", ""),
                             ("LOCALAPPDATA", ""), ("LOCALAPPDATA", "Programs"), ("USERPROFILE", "AppData")]:
        if os.environ.get(variable):
            general.add(os.path.normcase(str(Path(os.environ[variable]) / inside)))
    return {folder.rstrip("\\") + "\\" for folder in general}


def _check_room_in_kairo_trash(full_path: Path, size: int) -> None:
    """Kairo's trash is on C:. From another drive, moving there means copying everything first:
    refuse if that would leave too little space. Kairo only deletes what it can put back."""
    trash_drive = trash_dir().drive.upper()
    if full_path.drive.upper() == trash_drive:
        return  # the same drive: only a rename, which needs no space
    free = free_bytes(trash_drive + "\\")
    if free < size + KAIRO_TRASH_SPARE_BYTES:
        raise TrashError(f"Refused: the Recycle Bin cannot keep {full_path.name}, and copying it into Kairo's "
                         f"trash on {trash_drive} would leave {trash_drive} almost full ({free / 1024**3:,.1f} GB "
                         f"free, it needs {size / 1024**3:,.1f} GB). Kairo only deletes what it can put back.")


def gone_message(change: journal.Change) -> str:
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
