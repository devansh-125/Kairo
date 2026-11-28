"""Test helpers shared by several test files. Never touches the real Windows Recycle Bin.

The Windows Recycle Bin is FAKED with a folder: the fake moves the item there as $R...,
and writes a $I... file in exactly Windows' format (see agent/trash.py).
"""

import secrets
import shutil
import struct
import time
from pathlib import Path

import pytest

from agent import trash


def bin_info(original: Path, deleted_at: float, version: int = 2, size: int = 5) -> bytes:
    """A $I file exactly like Windows writes one."""
    filetime = int(deleted_at * 10_000_000) + trash.FILETIME_TO_UNIX
    if version == 2:
        path = (str(original) + "\0").encode("utf-16-le")
        return struct.pack("<qqqi", 2, size, filetime, len(path) // 2) + path
    return struct.pack("<qqq", 1, size, filetime) + str(original).encode("utf-16-le").ljust(520, b"\0")


def install_fake_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """A fixed drive with a 1,000 MB Recycle Bin, and a fake Recycle Bin folder.

    Change windows["type"] or windows["settings"] in a test to fake a USB stick, a full bin, ...
    """
    recycle_folder = tmp_path / "$Recycle.Bin" / "S-1-5-21-test"
    recycle_folder.mkdir(parents=True)
    windows = {"type": trash.DRIVE_FIXED, "settings": (1000, False), "bin": recycle_folder, "calls": []}

    def fake_send(paths: list[Path]) -> None:
        windows["calls"].append(len(paths))  # how many items each Windows call got
        for path in paths:
            code = secrets.token_hex(3).upper()
            shutil.move(str(path), str(recycle_folder / f"$R{code}{path.suffix}"))
            (recycle_folder / f"$I{code}{path.suffix}").write_bytes(bin_info(path, time.time()))

    monkeypatch.setattr(trash, "drive_type", lambda root: windows["type"])
    monkeypatch.setattr(trash, "bin_settings", lambda root: windows["settings"])
    monkeypatch.setattr(trash, "recycle_bin_folder", lambda drive: recycle_folder)
    monkeypatch.setattr(trash, "send_to_recycle_bin", fake_send)
    return windows
