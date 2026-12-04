"""Path safety check: the one gate every file tool must pass through.

Layer 1 (plain functions). Every file tool calls check_path() before it touches
anything. A path is allowed only if:
1. it has no Windows tricks (device names, hidden streams, network paths, ...),
2. it is NOT in a blocked area (Kairo itself, secrets, Windows system, other users),
3. it IS inside an allowed folder (config.py: the whole C:\\ and D:\\ drives, see D-16).
The blocked areas are hard-coded here, so editing config.py can never unblock them.
Tests: PS-01 to PS-23 in TEST_CASES.md (PS-09 and PS-21 to PS-23 are property tests, D-52).
"""

import os
import re
from pathlib import Path

from config import ALLOWED_ROOTS, EXTRA_BLOCKED, PROJECT_ROOT, SANDBOX

# Windows device names. A "file" with one of these names talks to hardware, not the disk.
RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {
    f"LPT{i}" for i in range(1, 10)
}

# "C:notes.txt" (no slash after the colon) means "notes.txt in whatever folder drive C is on now".
DRIVE_RELATIVE = re.compile(r"^[A-Za-z]:(?![\\/])")

HOME = Path.home()

# Folders and files that hold keys, passwords and logins, wherever they are.
SECRET_NAMES = {
    ".ssh", ".aws", ".azure", ".gnupg", ".kube", ".docker", ".claude", ".claude.json",
    ".netrc", ".git-credentials", ".pypirc", ".npmrc", ".git-old-backup", ".htpasswd",
    "id_rsa", "id_ed25519", "credentials", "credentials.json", "token.json",
    "secrets.json", "secrets.yaml", "secrets.yml", "secrets.toml",
}
# Name starts: ".env", ".env.local"... and Google's "client_secret_1234.json" login files.
SECRET_PREFIXES = (".env", "client_secret")
SECRET_SUFFIXES = {".pem", ".key", ".pfx", ".p12", ".kdbx", ".ppk", ".jks", ".keystore"}

# Windows itself. Changing these can break the laptop.
SYSTEM_FOLDERS = [
    Path(os.environ.get(name, default))
    for name, default in [
        ("SystemRoot", r"C:\Windows"),
        ("ProgramFiles", r"C:\Program Files"),
        ("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        ("ProgramData", r"C:\ProgramData"),
    ]
]
# Hidden system folders and files found at the top of every drive.
DRIVE_SYSTEM_NAMES = {
    "$recycle.bin", "system volume information", "recovery", "$winreagent", "config.msi",
    "pagefile.sys", "hiberfil.sys", "swapfile.sys", "dumpstack.log.tmp",
}


class PathNotAllowedError(ValueError):
    """Raised when a path is unsafe, blocked, or outside the allowed folders."""


def check_path(path: str, allowed_roots: list[Path] | None = None) -> Path:
    """Return the full, real path if it is safe and allowed. Otherwise refuse.

    A relative path like "Downloads/notes.pdf" always means "inside the first
    allowed folder" (the sandbox), never "inside the folder Kairo was started from" (D-13).
    """
    roots = ALLOWED_ROOTS if allowed_roots is None else allowed_roots
    if not roots:
        raise PathNotAllowedError("Refused: no allowed folders are set in config.py.")

    text = path.strip()
    if not text:
        raise PathNotAllowedError("Refused: the path is empty.")

    _refuse_control_characters(text)
    _refuse_special_prefixes(text)
    _refuse_drive_relative(text)
    _refuse_data_streams(text)
    _refuse_reserved_names(text)
    _refuse_trailing_dots_and_spaces(text)

    full_path = _to_full_path(text, roots)
    reason = blocked_reason(full_path)
    if reason:
        raise PathNotAllowedError(f"Refused: {full_path} {reason}.")
    real_roots = [root.resolve() for root in roots]
    if not any(full_path.is_relative_to(root) for root in real_roots):
        raise PathNotAllowedError(f"Refused: {full_path} is outside the allowed folders.")
    return full_path


def blocked_reason(full_path: Path) -> str | None:
    """Why this real path is blocked, or None if it is not. Also used to hide items in lists and searches.

    Works on lowercase text, not Path objects: search calls this for every file
    (50,000+ in my Downloads), and text checks are about 50 times faster.
    """
    key = _key(full_path)
    if _inside(key, KAIRO_KEY) and not _inside(key, SANDBOX_KEY):
        return "is part of Kairo itself"  # D-14: Kairo can never change its own rules
    if _is_secret(key):
        return "may hold secrets (keys, passwords or logins)"
    if _is_system(key):
        return "is a Windows system folder"
    if _is_other_user(key):
        return "belongs to another user on this PC"
    if any(_inside(key, _key(folder)) for folder in EXTRA_BLOCKED):
        return "is blocked in config.py"
    return None


# ---------- Windows tricks (checked on the raw text) ----------


def _refuse_control_characters(text: str) -> None:
    """Refuse hidden control characters like NUL or a line break, which Windows never allows in a name.
    A NUL once made check_path crash instead of refusing (found by Hypothesis, PS-21, D-52)."""
    if any(ord(character) < 32 for character in text):
        raise PathNotAllowedError(f"Refused: the path has a hidden control character (like NUL or a line break): {text!r}")


def _refuse_special_prefixes(text: str) -> None:
    r"""Refuse network paths (\\server\share) and device paths (\\?\..., \\.\...)."""
    if text.replace("/", "\\").startswith("\\\\"):
        raise PathNotAllowedError(f"Refused: network and device paths are not allowed: {text}")


def _refuse_drive_relative(text: str) -> None:
    """Refuse "C:notes.txt", whose real location depends on hidden state."""
    if DRIVE_RELATIVE.match(text):
        raise PathNotAllowedError(f"Refused: write a slash after the drive letter, like C:\\...: {text}")


def _refuse_data_streams(text: str) -> None:
    """Refuse hidden data streams like "a.txt:secret". A colon is only OK in "C:"."""
    if ":" in text[2:]:
        raise PathNotAllowedError(f"Refused: ':' is only allowed after a drive letter: {text}")


def _refuse_reserved_names(text: str) -> None:
    """Refuse Windows device names like CON or NUL in any part of the path."""
    for part in re.split(r"[\\/]", text):
        name = part.split(".")[0].strip().upper()
        if name in RESERVED_NAMES:
            raise PathNotAllowedError(f"Refused: '{part}' is a reserved Windows device name.")


def _refuse_trailing_dots_and_spaces(text: str) -> None:
    """Refuse a name that ends with a dot or a space, like "token.json." (D-52).

    Windows silently drops them, so "token.json." opens token.json: Kairo would check one name
    while Windows uses another. "." (this folder) and ".." (the folder above) are not names.
    """
    for part in re.split(r"[\\/]", text):
        if part not in (".", "..") and part.endswith((".", " ")):
            raise PathNotAllowedError(
                f"Refused: the name '{part}' ends with a dot or a space, which Windows silently drops "
                f"(so it would mean a different file). Write the name without it: {text}")


def _to_full_path(text: str, roots: list[Path]) -> Path:
    """Turn the text into a full, real path. Relative paths start at the first allowed folder."""
    path = Path(text)
    if not path.is_absolute():
        path = roots[0] / path
    return path.resolve()  # removes ".." and follows junctions/shortcuts to where they really point


# ---------- Blocked areas (checked on the real path, as lowercase text) ----------


def _key(path: Path) -> str:
    """A path as lowercase text with backslashes and no slash at the end, like 'c:\\users\\acer'."""
    return os.path.normcase(str(path)).rstrip("\\")


def _inside(key: str, folder_key: str) -> bool:
    """True if `key` is the folder itself or anything under it. 'c:\\users\\acer2' is NOT inside 'c:\\users\\acer'."""
    return key == folder_key or key.startswith(folder_key + "\\")


HOME_KEY = _key(HOME)
KAIRO_KEY = _key(PROJECT_ROOT)
SANDBOX_KEY = _key(SANDBOX)
APP_DATA_KEY = _key(HOME / "AppData")
TEMP_KEY = _key(HOME / "AppData" / "Local" / "Temp")
USERS_KEY = _key(HOME.parent)
PUBLIC_KEY = _key(HOME.parent / "Public")
SYSTEM_KEYS = [_key(folder) for folder in SYSTEM_FOLDERS]


def _home_top_name(key: str) -> str:
    """The first folder or file name under my home folder ("" if not inside it)."""
    if not key.startswith(HOME_KEY + "\\"):
        return ""
    return key[len(HOME_KEY) + 1:].split("\\", 1)[0]


def _is_secret(key: str) -> bool:
    """Secret names anywhere; every hidden '.' item at the top of my home folder (tool logins,
    tokens, command history); and AppData (browser logins, saved passwords), except AppData\\Local\\Temp."""
    for name in key.split("\\"):
        if name in SECRET_NAMES or name.startswith(SECRET_PREFIXES):
            return True
    if os.path.splitext(key)[1] in SECRET_SUFFIXES:
        return True
    if _home_top_name(key).startswith("."):
        return True
    return _inside(key, APP_DATA_KEY) and not _inside(key, TEMP_KEY)


def _is_system(key: str) -> bool:
    """Windows, Program Files, ProgramData, hidden system items at the top of a drive,
    and my registry files (NTUSER.DAT...) in my home folder."""
    if any(_inside(key, folder) for folder in SYSTEM_KEYS):
        return True
    if _home_top_name(key).startswith("ntuser"):
        return True
    parts = key.split("\\")
    return len(parts) >= 2 and parts[1] in DRIVE_SYSTEM_NAMES


def _is_other_user(key: str) -> bool:
    """Inside C:\\Users, only my own folder and Public are allowed."""
    if not key.startswith(USERS_KEY + "\\"):
        return False
    return not (_inside(key, HOME_KEY) or _inside(key, PUBLIC_KEY))
