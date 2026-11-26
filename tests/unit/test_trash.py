"""Unit tests for agent/trash.py, Kairo's "delete" and undo. Cases T-01 to T-17 in docs/TEST_CASES.md.

The Windows Recycle Bin is FAKED with a folder: the fake moves the item there as $R...,
and writes a $I... file in exactly Windows' format. The real Recycle Bin is never used
(tests/conftest.py makes that fail), except read-only questions to Windows at the end.
"""

import inspect
import secrets
import shutil
import struct
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from agent import journal, trash
from agent.trash import TrashError, can_recycle, delete, purge_old_trash, read_bin_info, undo
from servers.path_safety import PathNotAllowedError

NOW = datetime(2026, 11, 26, 14, 30, 0)


def bin_info(original: Path, deleted_at: float, version: int = 2, size: int = 5) -> bytes:
    """A $I file exactly like Windows writes one."""
    filetime = int(deleted_at * 10_000_000) + trash.FILETIME_TO_UNIX
    if version == 2:
        path = (str(original) + "\0").encode("utf-16-le")
        return struct.pack("<qqqi", 2, size, filetime, len(path) // 2) + path
    return struct.pack("<qqq", 1, size, filetime) + str(original).encode("utf-16-le").ljust(520, b"\0")


@pytest.fixture
def sandbox(tmp_path: Path) -> Path:
    root = tmp_path / "sandbox"
    (root / "Docs").mkdir(parents=True)
    (root / "Docs" / "notes.txt").write_text("hello")
    (root / "Docs" / "plan.txt").write_text("plan")
    return root


@pytest.fixture
def fake_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """A fixed drive with a 1,000 MB Recycle Bin, and a fake Recycle Bin folder."""
    recycle_folder = tmp_path / "$Recycle.Bin" / "S-1-5-21-test"
    recycle_folder.mkdir(parents=True)
    windows = {"type": trash.DRIVE_FIXED, "settings": (1000, False), "bin": recycle_folder}

    def fake_send(path: Path) -> None:
        code = secrets.token_hex(3).upper()
        shutil.move(str(path), str(recycle_folder / f"$R{code}{path.suffix}"))
        (recycle_folder / f"$I{code}{path.suffix}").write_bytes(bin_info(path, time.time()))

    monkeypatch.setattr(trash, "drive_type", lambda root: windows["type"])
    monkeypatch.setattr(trash, "bin_settings", lambda root: windows["settings"])
    monkeypatch.setattr(trash, "recycle_bin_folder", lambda drive: recycle_folder)
    monkeypatch.setattr(trash, "send_to_recycle_bin", fake_send)
    return windows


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
    monkeypatch.setattr(trash, "send_to_recycle_bin", lambda path: path.unlink())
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
    """T-11: says where it WOULD go and why; the file stays and nothing is journaled."""
    result = delete("Docs/notes.txt", dry_run=True, allowed_roots=[sandbox])
    assert result == {"dry_run": True, "path": str(sandbox / "Docs" / "notes.txt"), "place": "recycle_bin",
                      "why": "the Recycle Bin on " + sandbox.drive.upper() + " can keep it"}
    assert (sandbox / "Docs" / "notes.txt").exists() and journal.latest() == []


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


@pytest.mark.parametrize(("change_id", "reason"), [(None, "nothing to undo"), (99, "no change number 99")])
def test_undo_with_nothing_to_undo(sandbox: Path, change_id: int | None, reason: str) -> None:
    """T-13"""
    with pytest.raises(TrashError, match=reason):
        undo(change_id, allowed_roots=[sandbox])


def test_undo_twice_is_refused(sandbox: Path, fake_windows: dict) -> None:
    """T-13"""
    change_id = delete("Docs/notes.txt", allowed_roots=[sandbox])["change_id"]
    undo(change_id, allowed_roots=[sandbox])
    with pytest.raises(TrashError, match="already undone"):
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


def test_can_recycle_reads_real_windows_settings() -> None:
    """T-14 (read-only, real Windows): drive C: is fixed and has Recycle Bin settings."""
    assert trash.drive_type("C:\\") == trash.DRIVE_FIXED
    settings = trash.bin_settings("C:\\")
    assert settings is not None and settings[0] > 0
    assert trash.user_sid().startswith("S-1-5-")
    assert trash.recycle_bin_folder("C:").exists()
    assert can_recycle(Path(__file__))[0] is True
