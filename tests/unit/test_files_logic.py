"""Unit tests for servers/files_logic.py. Cases F-LS, F-FI and F-SR in docs/TEST_CASES.md.

Every test builds its own small sandbox inside pytest's tmp_path.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from servers import files_logic
from servers.files_logic import FileToolError, file_info, list_folder, search_files
from servers.path_safety import PathNotAllowedError

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows feature")


@pytest.fixture
def sandbox(tmp_path: Path) -> Path:
    """A small fake sandbox: a.txt, report.pdf, Docs/old_report.txt and an Empty folder."""
    root = tmp_path / "sandbox"
    (root / "Docs").mkdir(parents=True)
    (root / "Empty").mkdir()
    (root / "a.txt").write_text("hello")
    (root / "report.pdf").write_bytes(b"%PDF")
    (root / "Docs" / "old_report.txt").write_text("old")
    return root


def make_junction(link: Path, target: Path) -> None:
    """Create a Windows junction (a folder shortcut). No admin rights needed."""
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def names(items: list[dict]) -> list[str]:
    """Just the names, to keep the asserts short."""
    return [item["name"] for item in items]


# ---------- list_folder ----------


def test_list_sandbox_shows_folders_first(sandbox: Path) -> None:
    """F-LS-01"""
    result = list_folder(".", [sandbox])
    assert result["folder"] == "."
    assert names(result["items"]) == ["Docs", "Empty", "a.txt", "report.pdf"]
    a_txt = result["items"][2]
    assert a_txt["type"] == "file"
    assert a_txt["size_bytes"] == 5
    assert a_txt["path"] == "a.txt"
    assert result["truncated"] is False


def test_list_subfolder(sandbox: Path) -> None:
    """F-LS-02: paths stay short and relative, so the model can pass them back."""
    result = list_folder("Docs", [sandbox])
    assert result["items"] == [
        {"name": "old_report.txt", "path": "Docs/old_report.txt", "type": "file", "size_bytes": 3,
         "modified": result["items"][0]["modified"]}
    ]


def test_list_empty_folder(sandbox: Path) -> None:
    """F-LS-03"""
    assert list_folder("Empty", [sandbox])["items"] == []


def test_list_missing_folder(sandbox: Path) -> None:
    """F-LS-04"""
    with pytest.raises(FileToolError, match="Folder not found: Ghost"):
        list_folder("Ghost", [sandbox])


def test_list_a_file_is_refused(sandbox: Path) -> None:
    """F-LS-05"""
    with pytest.raises(FileToolError, match="Not a folder: a.txt"):
        list_folder("a.txt", [sandbox])


def test_list_outside_sandbox_is_refused(sandbox: Path) -> None:
    """F-LS-06"""
    with pytest.raises(PathNotAllowedError, match="outside the allowed folders"):
        list_folder(r"C:\NotKairo", [sandbox])


def test_list_stops_at_200_items(sandbox: Path) -> None:
    """F-LS-07"""
    many = sandbox / "Many"
    many.mkdir()
    for number in range(250):
        (many / f"f{number:03}.txt").write_text("x")
    result = list_folder("Many", [sandbox])
    assert len(result["items"]) == 200
    assert result["truncated"] is True


@windows_only
def test_list_shows_junction_as_link_without_following_it(sandbox: Path, tmp_path: Path) -> None:
    """A junction is shown as type 'link'. Kairo does not look behind it."""
    outside = tmp_path / "outside"
    outside.mkdir()
    make_junction(sandbox / "link", outside)
    items = {item["name"]: item for item in list_folder(".", [sandbox])["items"]}
    assert items["link"] == {"name": "link", "path": "link", "type": "link"}


# ---------- file_info ----------


def test_info_of_a_file(sandbox: Path) -> None:
    """F-FI-01"""
    info = file_info("a.txt", [sandbox])
    assert info["type"] == "file"
    assert info["size_bytes"] == 5
    assert info["extension"] == ".txt"
    assert info["created"] and info["modified"]


def test_info_of_a_folder(sandbox: Path) -> None:
    """F-FI-02"""
    info = file_info("Docs", [sandbox])
    assert info["type"] == "folder"
    assert "size_bytes" not in info


def test_info_missing_file(sandbox: Path) -> None:
    """F-FI-03"""
    with pytest.raises(FileToolError, match="Not found: ghost.txt"):
        file_info("ghost.txt", [sandbox])


def test_info_outside_sandbox_is_refused(sandbox: Path) -> None:
    """F-FI-04"""
    with pytest.raises(PathNotAllowedError, match="outside the allowed folders"):
        file_info("../config.py", [sandbox])


# ---------- search_files ----------


@pytest.mark.parametrize("name", ["report", "REPORT"])
def test_search_by_name_any_case_and_subfolders(sandbox: Path, name: str) -> None:
    """F-SR-01 and F-SR-02"""
    result = search_files(name_contains=name, allowed_roots=[sandbox])
    assert [item["path"] for item in result["results"]] == ["Docs/old_report.txt", "report.pdf"]


@pytest.mark.parametrize("extension", ["pdf", ".PDF", " .pdf "])
def test_search_by_extension(sandbox: Path, extension: str) -> None:
    """F-SR-03"""
    result = search_files(extension=extension, allowed_roots=[sandbox])
    assert names(result["results"]) == ["report.pdf"]


def test_search_by_date(sandbox: Path) -> None:
    """F-SR-04: a.txt was last changed 30 days ago, so a 7-day search skips it."""
    thirty_days_ago = time.time() - 30 * 24 * 60 * 60
    os.utime(sandbox / "a.txt", (thirty_days_ago, thirty_days_ago))
    result = search_files(modified_within_days=7, allowed_roots=[sandbox])
    assert "a.txt" not in names(result["results"])
    assert "report.pdf" in names(result["results"])


def test_search_nothing_found(sandbox: Path) -> None:
    """F-SR-05"""
    result = search_files(name_contains="zzz", allowed_roots=[sandbox])
    assert result == {"results": [], "total_found": 0, "truncated": False, "stopped_early": False}


def test_search_in_one_subfolder(sandbox: Path) -> None:
    result = search_files(name_contains="report", folder="Docs", allowed_roots=[sandbox])
    assert names(result["results"]) == ["old_report.txt"]


@windows_only
def test_search_does_not_follow_junctions(sandbox: Path, tmp_path: Path) -> None:
    """F-SR-06: a secret file behind a junction is never found."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret_report.txt").write_text("secret")
    make_junction(sandbox / "link", outside)
    result = search_files(name_contains="report", allowed_roots=[sandbox])
    assert "secret_report.txt" not in names(result["results"])


def test_search_limit(sandbox: Path) -> None:
    """F-SR-07"""
    many = sandbox / "Many"
    many.mkdir()
    for number in range(80):
        (many / f"note{number:02}.md").write_text("x")
    result = search_files(extension="md", limit=50, allowed_roots=[sandbox])
    assert len(result["results"]) == 50
    assert result["truncated"] is True
    assert result["total_found"] == 80  # the exact count, even beyond the limit


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        ({"limit": 0}, "limit must be between 1 and 200"),
        ({"limit": 201}, "limit must be between 1 and 200"),
        ({"modified_within_days": -1}, "cannot be negative"),
    ],
)
def test_search_bad_numbers(sandbox: Path, arguments: dict, reason: str) -> None:
    """F-SR-08"""
    with pytest.raises(FileToolError, match=reason):
        search_files(allowed_roots=[sandbox], **arguments)


def test_search_outside_sandbox_is_refused(sandbox: Path) -> None:
    with pytest.raises(PathNotAllowedError, match="outside the allowed folders"):
        search_files(folder=r"C:\NotKairo", allowed_roots=[sandbox])


# ---------- Blocked areas are hidden (D-16) ----------


def add_blocked_items(sandbox: Path) -> None:
    """Secrets and a program folder inside the fake sandbox."""
    (sandbox / ".ssh").mkdir()
    (sandbox / ".ssh" / "id_rsa_report").write_text("secret key")
    (sandbox / "Docs" / "server.pem").write_text("secret cert")
    (sandbox / "Docs" / ".env").write_text("PASSWORD=x")
    (sandbox / "node_modules" / "lib").mkdir(parents=True)
    (sandbox / "node_modules" / "lib" / "report.js").write_text("code")


def test_list_hides_blocked_items(sandbox: Path) -> None:
    """F-LS-08: secrets are not even shown by name."""
    add_blocked_items(sandbox)
    assert ".ssh" not in names(list_folder(".", [sandbox])["items"])
    assert names(list_folder("Docs", [sandbox])["items"]) == ["old_report.txt"]


def test_search_skips_blocked_and_program_folders(sandbox: Path) -> None:
    """F-SR-09: search never finds secrets, and skips node_modules."""
    add_blocked_items(sandbox)
    found = names(search_files(name_contains="report", allowed_roots=[sandbox])["results"])
    assert found == ["old_report.txt", "report.pdf"]
    assert names(search_files(extension="pem", allowed_roots=[sandbox])["results"]) == []


def test_search_stops_when_time_runs_out(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """F-SR-10: a very long search stops and says so, instead of running for minutes."""
    monkeypatch.setattr(files_logic, "MAX_SEARCH_SECONDS", -1)
    result = search_files(allowed_roots=[sandbox])
    assert result["stopped_early"] is True
    assert "smaller folder" in result["note"]
