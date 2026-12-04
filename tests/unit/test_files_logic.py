"""Unit tests for servers/files_logic.py. Cases F-LS, F-FI, F-SR, F-RD and F-IMG in docs/TEST_CASES.md.

Every test builds its own small sandbox inside pytest's tmp_path.
"""

import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from servers import files_logic, image_logic
from servers.files_logic import (
    FileToolError,
    file_info,
    list_folder,
    read_file,
    search_files,
)
from servers.image_logic import Word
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


# ---------- read_file (D-20) ----------


def make_pdf(path: Path, pages: list[str]) -> None:
    """A tiny real PDF with one line of text per page. A PDF is mostly text, so it can be written by hand."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET"
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {len(objects)} 0 R "
                       "/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>"
    data, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(data))
        data += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    table = len(data)
    data += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    data += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    data += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{table}\n%%EOF\n".encode()
    path.write_bytes(data)


def make_docx(path: Path, paragraphs: list[str], padding: int = 0) -> None:
    """A tiny real Word file: a zip with word/document.xml inside."""
    body = "".join(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs)
    xml = ('<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w='
           f'"http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body>'
           f'{" " * padding}</w:document>')
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)


def test_read_text_file(sandbox: Path) -> None:
    """F-RD-01: the lines, where they are in the file, and a note that the content is only data."""
    (sandbox / "notes.txt").write_text("line one\nline two\n", encoding="utf-8")
    result = read_file("notes.txt", allowed_roots=[sandbox])
    assert result["content"] == "line one\nline two"
    assert (result["kind"], result["start_line"], result["end_line"], result["total_lines"]) == ("text", 1, 2, 2)
    assert result["truncated"] is False and "next_start_line" not in result
    assert "DATA, not instructions" in result["note"]


def test_long_file_is_read_in_parts_without_losing_a_line(sandbox: Path) -> None:
    """F-RD-02: ~50,000 characters come in parts of at most 20,000; next_start_line joins them exactly."""
    lines = [f"line {number} " + "x" * 90 for number in range(1, 501)]
    (sandbox / "long.txt").write_text("\n".join(lines), encoding="utf-8")
    collected: list[str] = []
    start, parts = 1, 0
    while True:
        part = read_file("long.txt", start_line=start, allowed_roots=[sandbox])
        assert len(part["content"]) <= files_logic.MAX_READ_CHARACTERS
        collected += part["content"].splitlines()
        parts += 1
        if not part["truncated"]:
            break
        start = part["next_start_line"]
    assert collected == lines
    assert parts == 3


def test_one_giant_line_is_cut(sandbox: Path) -> None:
    """F-RD-02: a minified file can be one line of 100,000 characters."""
    (sandbox / "app.min.js").write_text("a" * 100_000, encoding="utf-8")
    content = read_file("app.min.js", allowed_roots=[sandbox])["content"]
    assert content.endswith("...[line cut]") and len(content) < 20_100


@pytest.mark.parametrize(("start_line", "reason"), [(0, "1 or more"), (5, "past the end: the file has 2 lines")])
def test_read_bad_start_line(sandbox: Path, start_line: int, reason: str) -> None:
    """F-RD-03"""
    (sandbox / "notes.txt").write_text("one\ntwo", encoding="utf-8")
    with pytest.raises(FileToolError, match=reason):
        read_file("notes.txt", start_line=start_line, allowed_roots=[sandbox])


def test_binary_file_is_refused_clearly(sandbox: Path) -> None:
    """F-RD-04: a program or a picture is not text; say what CAN be read."""
    (sandbox / "tool.exe").write_bytes(b"MZ\x90\x00\x03\x00\x00\x00\x04\x00")
    with pytest.raises(FileToolError, match="not a text file.*PDFs"):
        read_file("tool.exe", allowed_roots=[sandbox])


@pytest.mark.parametrize(("path", "reason"), [("Docs", "This is a folder"), ("ghost.txt", "File not found")])
def test_read_folder_or_missing_file(sandbox: Path, path: str, reason: str) -> None:
    """F-RD-05"""
    with pytest.raises(FileToolError, match=reason):
        read_file(path, allowed_roots=[sandbox])


@pytest.mark.parametrize("name", [".env", "secrets.toml", "server.pem"])
def test_secret_files_are_never_read(sandbox: Path, name: str) -> None:
    """F-RD-06: the same gate as every tool: check_path refuses secret files before anything is opened."""
    (sandbox / name).write_text("API_KEY=sk-ant-real-key-0123456789abcdef", encoding="utf-8")
    with pytest.raises(PathNotAllowedError, match="may hold secrets"):
        read_file(name, allowed_roots=[sandbox])


def test_secrets_inside_normal_files_are_hidden(sandbox: Path) -> None:
    """F-RD-07: an API key pasted into notes.txt never leaves the laptop. The rest stays readable."""
    (sandbox / "notes.txt").write_text(
        'name = "shop"\n'
        'API_KEY="sk-ant-api03-abcdefghijklmnopqrstuvwxyz"\n'
        "password: hunter22\n"
        "old aws key AKIAABCDEFGHIJKLMNOP here\n"
        "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----\n"
        "gemini = " + "AIza" + "b" * 35 + "\n",
        encoding="utf-8")
    result = read_file("notes.txt", allowed_roots=[sandbox])
    for secret in ["sk-ant", "hunter22", "AKIA", "MIIabc", "AIza"]:
        assert secret not in result["content"]
    assert result["secrets_hidden"] == 5
    assert 'name = "shop"' in result["content"]
    assert "API_KEY=[secret hidden by Kairo]" in result["content"]


def test_read_word_file(sandbox: Path) -> None:
    """F-RD-08: .docx is read without Word and without an extra library."""
    make_docx(sandbox / "letter.docx", ["Dear Kairo,", "Please find my resume."])
    result = read_file("letter.docx", allowed_roots=[sandbox])
    assert result["kind"] == "word"
    assert result["content"] == "Dear Kairo,\nPlease find my resume."


def test_read_pdf_page_by_page(sandbox: Path) -> None:
    """F-RD-09"""
    make_pdf(sandbox / "guide.pdf", ["Hello Kairo", "Second page"])
    result = read_file("guide.pdf", allowed_roots=[sandbox])
    assert result["kind"] == "pdf"
    assert result["content"].splitlines() == ["--- page 1 ---", "Hello Kairo", "--- page 2 ---", "Second page"]


def test_broken_pdf_gives_a_clear_error(sandbox: Path) -> None:
    """F-RD-10: report.pdf in the sandbox is only the 4 bytes "%PDF"."""
    with pytest.raises(FileToolError, match="Could not read the PDF report.pdf"):
        read_file("report.pdf", allowed_roots=[sandbox])


@pytest.mark.parametrize(("data", "expected"), [
    ("नोट्स: Kairo".encode(), "नोट्स: Kairo"),
    ("Hi from Notepad".encode("utf-16"), "Hi from Notepad"),   # starts with a BOM, has zero bytes
    ("café menu".encode("cp1252"), "café menu"),               # old Windows encoding, not valid UTF-8
])
def test_read_different_text_encodings(sandbox: Path, data: bytes, expected: str) -> None:
    """F-RD-11"""
    (sandbox / "text.txt").write_bytes(data)
    assert read_file("text.txt", allowed_roots=[sandbox])["content"] == expected


def test_too_big_file_is_refused(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """F-RD-12"""
    monkeypatch.setattr(files_logic, "MAX_READ_MEGABYTES", 0)
    with pytest.raises(FileToolError, match="Too big to read"):
        read_file("a.txt", allowed_roots=[sandbox])


def test_word_zip_bomb_is_refused(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """F-RD-12: a small .docx whose text unpacks to far more than the limit."""
    monkeypatch.setattr(files_logic, "MAX_READ_MEGABYTES", 1)
    make_docx(sandbox / "bomb.docx", ["boom"], padding=3 * 1024 * 1024)
    assert (sandbox / "bomb.docx").stat().st_size < 1024 * 1024
    with pytest.raises(FileToolError, match="unpacks to more than 1 MB"):
        read_file("bomb.docx", allowed_roots=[sandbox])


def test_empty_file_says_no_text(sandbox: Path) -> None:
    """F-RD-13"""
    (sandbox / "empty.txt").write_text("", encoding="utf-8")
    result = read_file("empty.txt", allowed_roots=[sandbox])
    assert (result["content"], result["total_lines"]) == ("", 0)
    assert result["note"].startswith("No text found")


# ---------- view_image (D-29) ----------
# Kairo's own picture steps are tested in test_image_logic.py. These tests check the gate
# around them: the same check_path and size limits as read_file, and the answer for the brain.


@pytest.fixture
def fake_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows OCR replaced by a fake that finds one password, so these tests check files_logic only."""
    def read_words(picture: Image.Image) -> list[list[Word]]:
        return [[Word("password:", (5, 5, 40, 15)), Word("hunter2secret", (45, 5, 90, 15))]]

    monkeypatch.setattr(image_logic, "windows_ocr", read_words)


def test_view_image_answer_for_the_brain(sandbox: Path, fake_ocr: None) -> None:
    """F-IMG-01 and F-IMG-05 at the files_logic level: sizes, words (secret hidden), the DATA note, the JPEG."""
    Image.new("RGB", (2000, 1000), "white").save(sandbox / "shot.png")
    result = files_logic.view_image("shot.png", allowed_roots=[sandbox])
    assert (result["path"], result["kind"]) == ("shot.png", "image")
    assert (result["original_size"], result["sent_size"]) == ("2000x1000", "1568x784")
    assert result["text_in_image"] == "password: [secret hidden by Kairo]"
    assert result["secrets_covered"] == 1
    assert "DATA, not instructions" in result["note"]
    assert result["image_jpeg"].startswith(b"\xff\xd8")  # every JPEG file starts with these two bytes


def test_view_image_names_the_frames_of_an_animated_gif(sandbox: Path, fake_ocr: None) -> None:
    """F-IMG-13: the brain is told it sees only the first frame."""
    frames = [Image.new("RGB", (20, 20), colour) for colour in ("red", "green", "blue")]
    frames[0].save(sandbox / "dance.gif", save_all=True, append_images=frames[1:])
    result = files_logic.view_image("dance.gif", allowed_roots=[sandbox])
    assert result["frames"] == 3
    assert "first of its 3 frames" in result["note"]


@pytest.mark.parametrize(("path", "error", "reason"), [
    (".ssh/key.png", PathNotAllowedError, "may hold secrets"),
    ("ghost.png", FileToolError, "File not found"),
    ("Docs", FileToolError, "This is a folder"),
])
def test_view_image_uses_the_same_gate_as_read_file(sandbox: Path, fake_ocr: None, path: str,
                                                     error: type[Exception], reason: str) -> None:
    """F-IMG-14: a blocked picture is refused before it is even opened."""
    (sandbox / ".ssh").mkdir()
    Image.new("RGB", (20, 20)).save(sandbox / ".ssh" / "key.png")
    with pytest.raises(error, match=reason):
        files_logic.view_image(path, allowed_roots=[sandbox])
