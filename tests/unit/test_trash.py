"""Unit tests for agent/trash.py, Kairo's "delete" and undo. Cases T-01 to T-34 in docs/TEST_CASES.md.

The Windows Recycle Bin is FAKED with a folder (the fake_windows fixture, tests/fakes.py).
The real Recycle Bin is never used (tests/conftest.py makes that fail), except read-only
questions to Windows at the end.
"""

import ctypes
import inspect
import os
import stat
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from agent import approvals, installed_apps, journal, trash
from agent.trash import TrashError, can_recycle, delete, purge_old_trash, read_bin_info
from agent.undo import UndoError, undo, undo_approval
from config import PROJECT_ROOT
from servers.path_safety import PathNotAllowedError
from tests.fakes import bin_info

NOW = datetime(2026, 11, 26, 14, 30, 0)


@pytest.fixture
def sandbox(tmp_path: Path) -> Path:
    root = tmp_path / "sandbox"
    (root / "Docs").mkdir(parents=True)
    (root / "Docs" / "notes.txt").write_text("hello")
    (root / "Docs" / "plan.txt").write_text("plan")
    return root


def in_bin(windows: dict) -> list[str]:
    return sorted(path.name[:2] for path in windows["bin"].iterdir())


# ---------- The Recycle Bin path ----------


def test_delete_goes_to_the_recycle_bin(sandbox: Path, fake_windows: dict) -> None:
    """T-01: the file leaves its folder, sits in the Recycle Bin, and the journal knows exactly where."""
    result = delete("Docs/notes.txt", allowed_roots=[sandbox])
    assert result["place"] == "recycle_bin" and result["dry_run"] is False
    assert not (sandbox / "Docs" / "notes.txt").exists()
    assert in_bin(fake_windows) == ["$I", "$R"]
    change = journal.get(result["change_id"])
    assert change.old_path == sandbox / "Docs" / "notes.txt"
    assert change.new_path.name.startswith("$R") and change.new_path.read_text() == "hello"


def test_undo_from_the_recycle_bin(sandbox: Path, fake_windows: dict) -> None:
    """T-02: the file comes back, and the Recycle Bin no longer lists it (its $I file is removed)."""
    change_id = delete("Docs/notes.txt", allowed_roots=[sandbox])["change_id"]
    result = undo(allowed_roots=[sandbox])
    assert result == {"restored": str(sandbox / "Docs" / "notes.txt"), "from": "recycle_bin", "change_id": change_id}
    assert (sandbox / "Docs" / "notes.txt").read_text() == "hello"
    assert in_bin(fake_windows) == []
    assert journal.get(change_id).undone is True


def test_finds_its_own_item_among_many(sandbox: Path, fake_windows: dict) -> None:
    """T-02: an older notes.txt from the same folder is already in the bin; undo restores the NEW one."""
    old = fake_windows["bin"]
    (old / "$ROLD111.txt").write_text("old version")
    (old / "$IOLD111.txt").write_bytes(bin_info(sandbox / "Docs" / "notes.txt", time.time() - 3600))
    delete("Docs/notes.txt", allowed_roots=[sandbox])
    undo(allowed_roots=[sandbox])
    assert (sandbox / "Docs" / "notes.txt").read_text() == "hello"
    assert (old / "$ROLD111.txt").exists()  # the old one stays in the bin, untouched


def test_recycled_but_not_found_is_a_clear_error(sandbox: Path, fake_windows: dict,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """T-17: if Windows says "done" but the item is not in the bin, say so; never journal a guess."""
    monkeypatch.setattr(trash, "send_to_recycle_bin", lambda paths: [path.unlink() for path in paths])
    with pytest.raises(TrashError, match="cannot find it there"):
        delete("Docs/notes.txt", allowed_roots=[sandbox])
    assert journal.latest() == []


# ---------- When the Recycle Bin cannot safely keep it: Kairo's trash ----------


@pytest.mark.parametrize(("change", "reason"), [
    ({"type": 2}, "not a fixed drive"),                      # a USB stick has no Recycle Bin
    ({"settings": (0, False)}, "bigger than the Recycle Bin's limit"),
    ({"settings": (1000, True)}, "set to delete files immediately"),
    ({"settings": None}, "no Recycle Bin settings"),
])
def test_unsafe_for_the_recycle_bin_goes_to_kairos_trash(sandbox: Path, fake_windows: dict,
                                                         temporary_data_dir: Path, change: dict, reason: str) -> None:
    """T-03 to T-06: Windows would delete these for good, so they go to Kairo's trash for 24 hours."""
    fake_windows.update(change)
    result = delete("Docs/notes.txt", allowed_roots=[sandbox], now=NOW)
    assert result["place"] == "kairo_trash" and reason in result["why"]
    assert result["kept_for_hours"] == 24
    kept = list((temporary_data_dir / "Trash").glob("20261126-143000-*/notes.txt"))
    assert len(kept) == 1 and kept[0].read_text() == "hello"
    assert in_bin(fake_windows) == []


def test_undo_from_kairos_trash(sandbox: Path, fake_windows: dict, temporary_data_dir: Path) -> None:
    """T-07"""
    fake_windows["type"] = 2
    delete("Docs/notes.txt", allowed_roots=[sandbox], now=NOW)
    assert undo(allowed_roots=[sandbox])["from"] == "kairo_trash"
    assert (sandbox / "Docs" / "notes.txt").read_text() == "hello"
    assert list((temporary_data_dir / "Trash").iterdir()) == []  # its empty folder is tidied up


def test_kairos_trash_is_emptied_after_24_hours(sandbox: Path, fake_windows: dict, temporary_data_dir: Path) -> None:
    """T-08: older than 24 hours is removed for good; newer stays; folders Kairo did not make are never touched."""
    fake_windows["type"] = 2
    delete("Docs/notes.txt", allowed_roots=[sandbox], now=NOW - timedelta(hours=25))
    delete("Docs/plan.txt", allowed_roots=[sandbox], now=NOW - timedelta(hours=23))
    (temporary_data_dir / "Trash" / "my own folder").mkdir()
    assert purge_old_trash(now=NOW) == 1
    names = sorted(path.name for path in (temporary_data_dir / "Trash").rglob("*.txt"))
    assert names == ["plan.txt"]
    assert (temporary_data_dir / "Trash" / "my own folder").exists()


def test_undo_after_the_trash_was_emptied_says_why(sandbox: Path, fake_windows: dict) -> None:
    """T-09"""
    fake_windows["type"] = 2
    delete("Docs/notes.txt", allowed_roots=[sandbox], now=NOW - timedelta(hours=25))
    purge_old_trash(now=NOW)
    with pytest.raises(TrashError, match="removed for good after 24 hours"):
        undo(allowed_roots=[sandbox])


# ---------- Safety ----------


def test_undo_never_overwrites(sandbox: Path, fake_windows: dict) -> None:
    """T-10: a new notes.txt was made after the delete. Undo stops; both files stay safe."""
    delete("Docs/notes.txt", allowed_roots=[sandbox])
    (sandbox / "Docs" / "notes.txt").write_text("new file")
    with pytest.raises(TrashError, match="never overwrites"):
        undo(allowed_roots=[sandbox])
    assert (sandbox / "Docs" / "notes.txt").read_text() == "new file"
    assert in_bin(fake_windows) == ["$I", "$R"]


def test_dry_run_changes_nothing(sandbox: Path, fake_windows: dict) -> None:
    """T-11: says what it is, where it WOULD go and why; the file stays and nothing is journaled."""
    result = delete("Docs/notes.txt", dry_run=True, allowed_roots=[sandbox])
    assert result == {"dry_run": True, "path": str(sandbox / "Docs" / "notes.txt"), "kind": "file",
                      "size_bytes": len("hello"), "place": "recycle_bin",
                      "why": "the Recycle Bin on " + sandbox.drive.upper() + " can keep it"}
    assert (sandbox / "Docs" / "notes.txt").exists() and journal.latest() == []


def test_dry_run_of_a_folder_says_how_much_it_holds(sandbox: Path, fake_windows: dict) -> None:
    """T-11 (D-25): before I approve deleting a folder, I see how many files and bytes are inside."""
    result = delete("Docs", dry_run=True, allowed_roots=[sandbox])
    assert (result["kind"], result["files"], result["size_bytes"]) == ("folder", 2, len("hello") + len("plan"))


@pytest.mark.parametrize(("path", "error", "reason"), [
    (".", TrashError, "whole allowed folder"),                       # the whole sandbox
    ("Docs/ghost.txt", TrashError, "Not found"),
    (r"C:\NotKairo\x.txt", PathNotAllowedError, "outside the allowed folders"),
    ("../../config.py", PathNotAllowedError, "Refused"),
])
def test_delete_refusals(sandbox: Path, fake_windows: dict, path: str, error: type, reason: str) -> None:
    """T-12: same gate as every tool, and never a whole allowed folder."""
    with pytest.raises(error, match=reason):
        delete(path, allowed_roots=[sandbox])


def test_never_deletes_a_folder_that_holds_kairo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """T-18 (D-26): a folder around Kairo's data (or around Kairo itself) is refused, even inside a
    folder Kairo may change: deleting it would take Kairo and its rules with it."""
    data = tmp_path / "outer" / "kairo-data"
    data.mkdir(parents=True)
    monkeypatch.setenv("KAIRO_DATA_DIR", str(data))
    with pytest.raises(TrashError, match="holds part of Kairo"):
        delete("outer", dry_run=True, allowed_roots=[tmp_path])
    home = PROJECT_ROOT.parent.parent  # if Kairo could ever change my whole home folder...
    with pytest.raises(TrashError, match="holds part of Kairo"):
        delete(str(PROJECT_ROOT.parent), dry_run=True, allowed_roots=[home])  # ...my Desktop holds Kairo


def test_never_a_main_windows_folder_itself(sandbox: Path, fake_windows: dict,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """T-19 (D-27): what is INSIDE Documents can go; Documents itself never."""
    monkeypatch.setattr(trash, "main_folders", lambda: frozenset({os.path.normcase(str(sandbox / "Docs"))}))
    with pytest.raises(TrashError, match="main Windows folders"):
        delete("Docs", dry_run=True, allowed_roots=[sandbox])
    assert delete("Docs/notes.txt", dry_run=True, allowed_roots=[sandbox])["place"] == "recycle_bin"


@pytest.mark.skipif(sys.platform != "win32", reason="the system mark is a Windows feature")
def test_never_a_windows_system_file(sandbox: Path, fake_windows: dict) -> None:
    """T-20 (D-27): files Windows marks as its own (like desktop.ini) are refused."""
    ctypes.windll.kernel32.SetFileAttributesW(str(sandbox / "Docs" / "notes.txt"), stat.FILE_ATTRIBUTE_SYSTEM)
    with pytest.raises(TrashError, match="Windows system file"):
        delete("Docs/notes.txt", dry_run=True, allowed_roots=[sandbox])


WSA_PACKAGE = "MicrosoftCorporationII.WindowsSubsystemForAndroid_0001_x64__8wekyb3d8bbwe"


@pytest.fixture
def android_app(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Like my real Desktop: a downloaded folder that Windows Subsystem for Android RUNS FROM (D-35)."""
    app_folder = sandbox / "WSA_Release" / "WSA_x64"
    app_folder.mkdir(parents=True)
    (app_folder / "WsaClient.exe").write_text("app")
    app = installed_apps.InstalledApp(app_folder, "ms-resource:WsaDisplayName", WSA_PACKAGE)
    monkeypatch.setattr(installed_apps, "installed_apps", lambda: [app])
    return app_folder


@pytest.mark.parametrize("path, relation", [("WSA_Release", "holds"), ("WSA_Release/WSA_x64", "is the folder of"),
                                            ("WSA_Release/WSA_x64/WsaClient.exe", "is part of")])
def test_never_the_folder_an_installed_app_runs_from(sandbox: Path, fake_windows: dict, android_app: Path,
                                                     path: str, relation: str) -> None:
    """T-33 (D-35): refused BEFORE any card, with the app's name and how to uninstall it, never "error 124"."""
    with pytest.raises(TrashError, match=f"{relation} Windows Subsystem For Android, an installed app") as refused:
        delete(path, dry_run=True, allowed_roots=[sandbox])
    assert "Uninstall it first: Settings → Apps → Installed apps → Windows Subsystem For Android" in str(refused.value)
    assert delete("Docs/notes.txt", dry_run=True, allowed_roots=[sandbox])["place"] == "recycle_bin"  # others: fine


def test_an_app_folder_never_becomes_a_card(write_sandbox: Path, fake_windows: dict,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """T-33: the AI gets the reason at once; I never approve something Windows will refuse."""
    app = installed_apps.InstalledApp(write_sandbox / "Docs", "Some App")
    monkeypatch.setattr(installed_apps, "installed_apps", lambda: [app])
    with pytest.raises(TrashError, match="Some App, an installed app"):
        approvals.create("delete", {"paths": ["Docs"]})
    assert approvals.waiting() == []


def test_general_folders_never_count_as_an_app(sandbox: Path, fake_windows: dict,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """T-34: a junk entry naming one of my main folders (or Program Files) blocks nothing."""
    monkeypatch.setattr(trash, "main_folders", lambda: frozenset({os.path.normcase(str(sandbox / "Docs"))}))
    monkeypatch.setattr(installed_apps, "installed_apps", lambda: [installed_apps.InstalledApp(sandbox / "Docs", "Junk")])
    assert delete("Docs/notes.txt", dry_run=True, allowed_roots=[sandbox])["place"] == "recycle_bin"
    general = trash._too_general_for_apps()
    assert os.path.normcase(os.environ["ProgramFiles"]) + "\\" in general
    assert os.path.normcase(os.environ["LOCALAPPDATA"]) + "\\" in general


def test_never_a_copy_that_would_fill_the_drive(sandbox: Path, fake_windows: dict,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """T-21 (D-27): from another drive, Kairo's trash needs a full copy. Refused if that would leave
    the drive almost full; fine with room to spare."""
    fake_windows["type"] = 2  # the Recycle Bin cannot keep it, so it would go to Kairo's trash...
    monkeypatch.setattr(trash, "trash_dir", lambda: Path("Z:/Kairo/Trash"))  # ...which is on another drive
    monkeypatch.setattr(trash, "free_bytes", lambda root: 1024**3)  # 1 GB free
    with pytest.raises(TrashError, match="almost full"):
        delete("Docs/notes.txt", dry_run=True, allowed_roots=[sandbox])
    monkeypatch.setattr(trash, "free_bytes", lambda root: 50 * 1024**3)
    assert delete("Docs/notes.txt", dry_run=True, allowed_roots=[sandbox])["place"] == "kairo_trash"


def test_never_a_folder_around_one_i_blocked(sandbox: Path, fake_windows: dict,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """T-22 (D-27): a folder in EXTRA_BLOCKED cannot be deleted by deleting the folder around it."""
    private = sandbox / "Docs" / "Private"
    private.mkdir()
    monkeypatch.setattr(trash, "EXTRA_BLOCKED", [private])
    with pytest.raises(TrashError, match="which you blocked"):
        delete("Docs", dry_run=True, allowed_roots=[sandbox])


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows feature")
def test_never_a_link_because_it_would_delete_its_target(sandbox: Path, fake_windows: dict) -> None:
    """T-24 (D-27): Documents holds links like "My Music". Paths are followed to where they point,
    so deleting a link would delete the folder it points to. Links are refused; the real folder is fine."""
    subprocess.run(["cmd", "/c", "mklink", "/J", str(sandbox / "link to Docs"), str(sandbox / "Docs")],
                   check=True, capture_output=True)
    with pytest.raises(TrashError, match="is a link to"):
        delete("link to Docs", dry_run=True, allowed_roots=[sandbox])
    with pytest.raises(TrashError, match="is a link to"):
        delete(str(sandbox / "link to Docs"), dry_run=True, allowed_roots=[sandbox])
    assert delete("Docs", dry_run=True, allowed_roots=[sandbox])["kind"] == "folder"


def test_many_items_go_in_a_few_windows_calls(sandbox: Path, fake_windows: dict,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """T-26 (D-28): with groups of 5, 12 files take 3 Windows calls (5 + 5 + 2), not 12 (for real:
    groups of 500), and every item is journaled with its exact place in the bin and its approval."""
    monkeypatch.setattr(trash, "RECYCLE_GROUP", 5)
    shots = sandbox / "Shots"
    shots.mkdir()
    for number in range(12):
        (shots / f"shot{number:02}.png").write_bytes(b"x")
    result = trash.delete_many([str(path) for path in sorted(shots.iterdir())], allowed_roots=[sandbox], approval=7)
    assert len(result["done"]) == 12 and result["failed"] == []
    assert fake_windows["calls"] == [5, 5, 2]
    assert not any(shots.iterdir())
    changes = journal.for_approval(7)
    assert len(changes) == 12 and all(change.new_path.name.startswith("$R") for change in changes)


def test_undo_everything_from_one_approval(sandbox: Path, fake_windows: dict) -> None:
    """T-27 (D-28): "undo that" after a big delete puts every item back, each to its own place."""
    paths = [str(sandbox / "Docs" / name) for name in ("notes.txt", "plan.txt")]
    trash.delete_many(paths, allowed_roots=[sandbox], approval=7)
    assert undo_approval(7, allowed_roots=[sandbox]) == {"approval": 7, "restored_count": 2, "failed": []}
    assert (sandbox / "Docs" / "notes.txt").read_text() == "hello" and (sandbox / "Docs" / "plan.txt").exists()
    with pytest.raises(UndoError, match="Nothing from approval 7 is left to undo"):
        undo_approval(7, allowed_roots=[sandbox])


def test_undo_of_an_approval_never_overwrites(sandbox: Path, fake_windows: dict) -> None:
    """T-28 (D-28): something new took one old name: that item stays in the bin and is reported;
    the others still come back."""
    paths = [str(sandbox / "Docs" / name) for name in ("notes.txt", "plan.txt")]
    trash.delete_many(paths, allowed_roots=[sandbox], approval=7)
    (sandbox / "Docs" / "plan.txt").write_text("a new plan")
    result = undo_approval(7, allowed_roots=[sandbox])
    assert result["restored_count"] == 1 and "never overwrites" in result["failed"][0]["error"]
    assert (sandbox / "Docs" / "notes.txt").read_text() == "hello"
    assert (sandbox / "Docs" / "plan.txt").read_text() == "a new plan"


def test_one_look_at_the_bin_finds_a_whole_group(fake_windows: dict, tmp_path: Path) -> None:
    """T-29 (D-28): one scan of the bin finds every item deleted since a time; older ones are left out."""
    folder = fake_windows["bin"]
    (folder / "$ROLD.txt").write_text("old")
    (folder / "$IOLD.txt").write_bytes(bin_info(tmp_path / "a.txt", time.time() - 3600))
    for name in ("a", "b"):
        (folder / f"$R{name.upper()}1.txt").write_text(name)
        (folder / f"$I{name.upper()}1.txt").write_bytes(bin_info(tmp_path / f"{name}.txt", time.time()))
    found = trash.recycle_bin_items("C:", since=time.time() - 60)
    assert {Path(key).name: item.name for key, item in found.items()} == {"a.txt": "$RA1.txt", "b.txt": "$RB1.txt"}


@pytest.mark.parametrize(("change_id", "reason"), [(None, "nothing to undo"), (99, "no change number 99")])
def test_undo_with_nothing_to_undo(sandbox: Path, change_id: int | None, reason: str) -> None:
    """T-13"""
    with pytest.raises(UndoError, match=reason):
        undo(change_id, allowed_roots=[sandbox])


def test_undo_twice_is_refused(sandbox: Path, fake_windows: dict) -> None:
    """T-13"""
    change_id = delete("Docs/notes.txt", allowed_roots=[sandbox])["change_id"]
    undo(change_id, allowed_roots=[sandbox])
    with pytest.raises(UndoError, match="already undone"):
        undo(change_id, allowed_roots=[sandbox])


def test_undo_only_takes_a_journal_number() -> None:
    """T-16: undo can never be pointed at an arbitrary path: it only moves back what Kairo moved."""
    assert list(inspect.signature(undo).parameters) == ["change_id", "allowed_roots", "now"]


# ---------- Pieces ----------


@pytest.mark.parametrize("version", [1, 2])
def test_read_windows_recycle_bin_info(version: int) -> None:
    """T-14: both formats Windows uses for $I files (Windows 10/11, and Vista to 8.1)."""
    path, when = read_bin_info(bin_info(Path(r"C:\Users\Acer\Docs\notes.txt"), 1795000000.0, version))
    assert path == Path(r"C:\Users\Acer\Docs\notes.txt")
    assert when == pytest.approx(1795000000.0)


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows feature")
def test_folder_size_never_follows_junctions(sandbox: Path, tmp_path: Path) -> None:
    """T-15: a folder's size counts its files, but not what a junction (a folder shortcut) points to."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "big.bin").write_bytes(b"x" * 10_000)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(sandbox / "Docs" / "link"), str(elsewhere)],
                   check=True, capture_output=True)
    assert trash.size_of(sandbox / "Docs") == len("hello") + len("plan")


def test_main_folders_come_from_windows() -> None:
    """T-19 (read-only, real Windows): Windows says where my main folders really are (Pictures may
    live in OneDrive), and home, Documents and Downloads are all protected."""
    documents = trash.known_folder(trash.MAIN_FOLDERS["Documents"])
    assert documents is not None and documents.exists()
    for folder in (documents, Path.home(), Path.home() / "Downloads"):
        assert os.path.normcase(str(folder.resolve())) in trash.main_folders()


def test_can_recycle_reads_real_windows_settings() -> None:
    """T-14 (read-only, real Windows): drive C: is fixed and has Recycle Bin settings."""
    assert trash.drive_type("C:\\") == trash.DRIVE_FIXED
    settings = trash.bin_settings("C:\\")
    assert settings is not None and settings[0] > 0
    assert trash.user_sid().startswith("S-1-5-")
    assert trash.recycle_bin_folder("C:").exists()
    # A small file ON C: (with its size given, so it need not exist). Not Path(__file__): GitHub's computer
    # keeps the code on D:, where Windows has no Recycle Bin settings, so the answer there is rightly False.
    ok, why = can_recycle(Path("C:\\") / "small-file.txt", size_bytes=1)
    assert ok is True, why
