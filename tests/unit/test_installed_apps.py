"""Unit tests for agent/installed_apps.py (D-35). Cases T-34 and T-35 in docs/TEST_CASES.md.

Most tests use made-up apps. The last ones read Windows' REAL lists on purpose (read-only):
the other tests never do (tests/conftest.py replaces installed_apps()).
"""

import os
from pathlib import Path

import pytest

from agent import installed_apps
from agent.installed_apps import InstalledApp, app_holding, readable_name
from agent.installed_apps import (
    installed_apps as real_installed_apps,  # before conftest replaces it
)

WSA = "MicrosoftCorporationII.WindowsSubsystemForAndroid_2308.40000.3.0_x64__8wekyb3d8bbwe"


def key(folder: Path) -> str:
    return os.path.normcase(str(folder)) + "\\"


def test_the_folder_inside_it_and_around_it_all_count(tmp_path: Path) -> None:
    """T-33: the app's folder itself, anything inside it, and a folder that holds it."""
    app = InstalledApp(tmp_path / "WSA" / "WSA_x64", "Android")
    for path in (tmp_path / "WSA" / "WSA_x64", tmp_path / "WSA" / "WSA_x64" / "a.dll", tmp_path / "WSA"):
        assert app_holding(path, [app], set()) == app, path
    assert app_holding(Path(str(tmp_path / "WSA").upper()), [app], set()) == app  # Windows ignores case


def test_a_neighbour_with_a_similar_name_does_not_count(tmp_path: Path) -> None:
    """T-33: "WSA_x64 old" is not inside "WSA_x64" (the ending \\ makes the difference)."""
    app = InstalledApp(tmp_path / "WSA_x64", "Android")
    assert app_holding(tmp_path / "WSA_x64 old", [app], set()) is None
    assert app_holding(tmp_path / "notes.txt", [app], set()) is None


def test_junk_entries_never_block_everything(tmp_path: Path) -> None:
    """T-34: an app listed at C:\\ or at a too-general folder (like my Desktop) is ignored."""
    desktop = tmp_path / "Desktop"
    junk = [InstalledApp(Path("C:\\"), "Junk at the drive"), InstalledApp(desktop, "Junk at the Desktop")]
    assert app_holding(desktop / "old folder", junk, {key(desktop)}) is None


def test_a_readable_name_for_a_packaged_app() -> None:
    """T-35: Windows' name when it knows the package; otherwise the package name, split into words."""
    assert readable_name(InstalledApp(Path("C:\\x"), "VLC media player")) == "VLC media player"
    made_up = WSA.replace("2308", "0001")  # not installed: Windows cannot help, so the fallback is used
    assert readable_name(InstalledApp(Path("C:\\x"), "ms-resource:WsaDisplayName", made_up)) == \
        "Windows Subsystem For Android"


def test_the_lists_are_read_once_then_kept_for_a_while(monkeypatch: pytest.MonkeyPatch) -> None:
    """A big delete asks for every item: Windows' lists are read once, not 1,000 times."""
    reads: list[str] = []
    monkeypatch.setattr(installed_apps, "_packaged_apps", lambda: reads.append("packaged") or [])
    monkeypatch.setattr(installed_apps, "_classic_apps", lambda: reads.append("classic") or [])
    monkeypatch.setattr(installed_apps, "_cache", None)
    for _ in range(3):
        real_installed_apps()
    assert reads == ["packaged", "classic"]


# ---------- Windows' real lists (read-only) ----------


def test_windows_real_app_lists_can_be_read() -> None:
    """T-35: every Windows 11 has packaged apps; each one has a full folder path."""
    packaged, classic = installed_apps._packaged_apps(), installed_apps._classic_apps()
    assert packaged, "Windows lists no packaged apps?"
    assert all(app.folder.is_absolute() and app.package for app in packaged)
    assert all(app.folder.is_absolute() and not app.package for app in classic)


def test_a_real_packaged_app_gets_a_readable_name() -> None:
    """T-35: never "ms-resource:..." in a message to me."""
    coded = [app for app in installed_apps._packaged_apps() if app.name.startswith("ms-resource:")]
    if not coded:
        pytest.skip("no packaged app with a coded name on this PC")
    assert not readable_name(coded[0]).startswith("ms-resource")
