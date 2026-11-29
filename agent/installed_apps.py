"""Which folders do installed apps run from? So delete and move never break an app (D-35).

Layer 3 (safety helper). Windows keeps two lists, both read from the registry (nothing runs):
- packaged apps (Store apps, and apps registered from a folder, like Windows Subsystem for
  Android on my Desktop): each has a PackageRootFolder;
- classic programs (Settings → Apps): many have an InstallLocation.
Deleting such a folder would break the app, and Windows refuses anyway while the app runs: the real
bug was "error 124" after I approved, and the AI guessing "too big" (DEVLOG 2026-11-29).
The lists are read again after CACHE_SECONDS, so a big delete reads them once, not per file.
Tests: T-33 to T-35 in TEST_CASES.md. Other tests never read my real apps (tests/conftest.py).
"""

import ctypes
import os
import re
import time
import winreg
from dataclasses import dataclass, field
from pathlib import Path

PACKAGES_KEY = (winreg.HKEY_CURRENT_USER,
                r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages")
UNINSTALL_KEYS = [
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
]
CACHE_SECONDS = 30

_cache: tuple[float, list["InstalledApp"]] | None = None


@dataclass(frozen=True)
class InstalledApp:
    """One app and the folder it runs from. `package` is set for packaged apps (to find a readable name)."""

    folder: Path
    name: str
    package: str = ""
    # The folder for comparing: Windows ignores letter case, and the ending \ means "inside". Worked out
    # once: a big delete compares 1,000 files with ~500 apps (0.54 s when worked out each time).
    key: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", os.path.normcase(str(self.folder)).rstrip("\\") + "\\")


def installed_apps() -> list[InstalledApp]:
    """Every installed app that names its folder. Read again after CACHE_SECONDS."""
    global _cache
    if _cache is None or time.monotonic() - _cache[0] > CACHE_SECONDS:
        _cache = (time.monotonic(), _packaged_apps() + _classic_apps())
    return _cache[1]


def app_holding(path: Path, apps: list[InstalledApp], ignore: set[str]) -> InstalledApp | None:
    """The app whose folder `path` is, is inside, or holds. `ignore` = folders too general to count
    (normcase, ending in \\), like C:\\ or Program Files: a junk entry must never block everything."""
    here = os.path.normcase(str(path)).rstrip("\\") + "\\"
    for app in apps:
        folder = app.key
        if folder in ignore or len(folder) <= 3:  # 3 = a whole drive, like "c:\"
            continue
        if here.startswith(folder) or folder.startswith(here):
            return app
    return None


def readable_name(app: InstalledApp) -> str:
    """'Windows Subsystem for Android' instead of 'ms-resource:WsaDisplayName'."""
    if not app.name.startswith("ms-resource:"):
        return app.name
    package_name = app.package.split("_")[0]
    key = app.name.split(":", 1)[1].lstrip("/")
    for text in (f"@{{{app.package}?ms-resource://{package_name}/Resources/{key}}}",
                 f"@{{{app.package}?{app.name}}}",
                 f"@{{{app.package}?ms-resource://{package_name}/{key}}}"):
        found = _load_indirect(text)
        if found:
            return found
    # "MicrosoftCorporationII.WindowsSubsystemForAndroid" → "Windows Subsystem For Android"
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", package_name.split(".")[-1])


# ---------- Reading Windows' lists ----------


def _packaged_apps() -> list[InstalledApp]:
    apps = []
    for package, values in _subkeys(*PACKAGES_KEY, ("PackageRootFolder", "DisplayName")):
        folder = _folder(values.get("PackageRootFolder"))
        if folder:
            apps.append(InstalledApp(folder, str(values.get("DisplayName") or package), package))
    return apps


def _classic_apps() -> list[InstalledApp]:
    apps = []
    for hive, path in UNINSTALL_KEYS:
        for entry, values in _subkeys(hive, path, ("InstallLocation", "DisplayName")):
            folder = _folder(values.get("InstallLocation"))
            if folder:
                apps.append(InstalledApp(folder, str(values.get("DisplayName") or entry)))
    return apps


def _subkeys(hive: int, path: str, names: tuple[str, ...]) -> list[tuple[str, dict[str, object]]]:
    """Each subkey's name and the wanted values. A key that cannot be read is skipped, never a crash."""
    found = []
    try:
        with winreg.OpenKey(hive, path) as parent:
            for index in range(winreg.QueryInfoKey(parent)[0]):
                try:
                    name = winreg.EnumKey(parent, index)
                    with winreg.OpenKey(parent, name) as key:
                        found.append((name, {value: _value(key, value) for value in names}))
                except OSError:
                    continue
    except OSError:
        pass
    return found


def _value(key: winreg.HKEYType, name: str) -> object:
    try:
        return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def _folder(value: object) -> Path | None:
    """A full folder path from the registry, or None for junk (empty, quoted, relative)."""
    if not isinstance(value, str):
        return None
    text = os.path.expandvars(value.strip().strip('"').strip())
    if not text:
        return None
    folder = Path(text)
    return folder if folder.is_absolute() else None


def _load_indirect(text: str) -> str:
    """Ask Windows to turn a packaged app's '@{package?ms-resource:...}' into its real name."""
    buffer = ctypes.create_unicode_buffer(512)
    if ctypes.windll.shlwapi.SHLoadIndirectString(text, buffer, len(buffer), None) != 0:
        return ""
    return buffer.value
