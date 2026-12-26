"""Integration tests: talk to files_server through MCP, like Claude Code does.

In-process tests point the server at a tmp_path sandbox (never the real one).
The stdio test starts the server as a real separate process, exactly like
Claude Code, and only sends a call that is refused, so it touches nothing.
"""

import json
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp_types import ImageContent, TextContent
from PIL import Image

from agent import approvals, current_question, killswitch, memory
from agent.embeddings import FakeEmbedder
from config import PROJECT_ROOT
from servers import files_logic, files_server, image_logic
from servers.files_server import mcp
from servers.image_logic import Word
from servers.tool_runner import question_reader

pytestmark = pytest.mark.anyio

# Every tool declares its permission level (CLAUDE.md). Only READ tools are marked read-only.
LEVELS = {"list_folder": "READ", "file_info": "READ", "search_files": "READ", "read_file": "READ",
          "view_image": "READ", "recent_changes": "READ", "undo_change": "WRITE", "move_files": "WRITE", "rename_file": "WRITE",
          "create_folder": "WRITE", "delete_files": "DANGEROUS",
          "delete_matching": "DANGEROUS"}


@pytest.fixture(autouse=True)
def at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """File memory's background step runs at once here, so a test sees its result (and no thread outlives it)."""
    monkeypatch.setattr(files_server, "_later", lambda work: work())


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the server's ALLOWED_ROOTS at a temporary sandbox with one file."""
    root = tmp_path / "sandbox"
    root.mkdir()
    (root / "a.txt").write_text("hello")
    monkeypatch.setattr(files_logic, "ALLOWED_ROOTS", [root])
    return root


async def test_server_offers_its_tools_with_their_levels() -> None:
    """Each tool says READ, WRITE or DANGEROUS. AP-08 and K-03: no tool can approve, stop or resume."""
    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert {name: tool.meta["kairo_level"] for name, tool in tools.items()} == LEVELS
    for name, tool in tools.items():
        assert tool.annotations.read_only_hint is (LEVELS[name] == "READ")
    assert tools["delete_files"].annotations.destructive_hint is True
    # AP-08 and K-03: no tool can approve, refuse, stop or resume anything. Only Kairo's own windows can.
    assert not any(word in name for name in tools for word in ("approve", "deny", "ticket", "stop", "resume", "kill"))


async def test_delete_through_mcp_only_makes_a_ticket(write_sandbox: Path, fake_windows: dict,
                                                      temporary_activity_log: Path) -> None:
    """F-DEL-01 through MCP: the file stays; the model gets a ticket; the log says "waiting"."""
    async with Client(mcp) as client:
        result = await client.call_tool("delete_files", {"paths": ["Docs/notes.txt"]})
    assert result.is_error is False
    ticket = result.structured_content["ticket"]
    assert result.structured_content["needs_approval"] is True
    assert (write_sandbox / "Docs" / "notes.txt").exists()
    line = json.loads(temporary_activity_log.read_text(encoding="utf-8").splitlines()[-1])
    assert (line["tool"], line["level"], line["status"]) == ("delete_files", "DANGEROUS", "waiting")
    assert line["summary"] == f"waiting for your approval (ticket {ticket}, 1 item)"


async def test_after_my_approval_the_model_can_list_and_undo(write_sandbox: Path, fake_windows: dict) -> None:
    """F-DEL-03 and F-DEL-04 through MCP. The approval itself happens outside MCP, as in the panel."""
    async with Client(mcp) as client:
        result = await client.call_tool("delete_files", {"paths": ["Docs/notes.txt"]})
        approvals.approve(result.structured_content["ticket"], by="panel")  # my click, never the model
        changes = (await client.call_tool("recent_changes", {})).structured_content["changes"]
        undone = await client.call_tool("undo_change", {"change_id": changes[0]["change_id"]})
    assert undone.is_error is False
    assert (write_sandbox / "Docs" / "notes.txt").read_text() == "hello"


async def test_list_folder_through_mcp(sandbox: Path) -> None:
    async with Client(mcp) as client:
        result = await client.call_tool("list_folder", {"folder": "."})
    assert result.is_error is False
    assert result.structured_content["items"][0]["name"] == "a.txt"


async def test_refusal_reaches_the_model_as_a_clear_error(sandbox: Path) -> None:
    """A refused path is not a crash: the model gets is_error=True and the reason."""
    async with Client(mcp) as client:
        result = await client.call_tool("file_info", {"path": "../config.py"})
    assert result.is_error is True
    assert "outside the allowed folders" in result.content[0].text


async def test_every_tool_call_writes_one_log_line(sandbox: Path, temporary_activity_log: Path) -> None:
    """L-06: one line per call, with status and a short summary, never file contents."""
    (sandbox / "a.txt").write_text("TOP SECRET CONTENT")
    async with Client(mcp) as client:
        await client.call_tool("search_files", {"name_contains": "a"})
        await client.call_tool("file_info", {"path": "../config.py"})
    text = temporary_activity_log.read_text(encoding="utf-8")
    ok, refused = [json.loads(line) for line in text.splitlines()]
    assert (ok["server"], ok["tool"], ok["level"], ok["status"], ok["summary"]) == (
        "kairo-files", "search_files", "READ", "ok", "1 found")
    assert ok["args"]["name_contains"] == "a" and isinstance(ok["ms"], int)
    assert refused["status"] == "refused" and "outside the allowed folders" in refused["summary"]
    assert "TOP SECRET CONTENT" not in text


async def test_read_file_through_mcp_logs_lines_never_content(sandbox: Path, temporary_activity_log: Path) -> None:
    """F-RD-01 and L-06: the model gets the text; the log only says which lines were read."""
    (sandbox / "notes.txt").write_text("TOP SECRET PLAN\npassword: hunter22\n", encoding="utf-8")
    async with Client(mcp) as client:
        result = await client.call_tool("read_file", {"path": "notes.txt"})
    assert result.is_error is False
    assert result.structured_content["content"] == "TOP SECRET PLAN\npassword: [secret hidden by Kairo]"
    log_text = temporary_activity_log.read_text(encoding="utf-8")
    line = json.loads(log_text.splitlines()[-1])
    assert (line["tool"], line["status"], line["summary"]) == (
        "read_file", "ok", "text, lines 1-2 of 2, 1 secrets hidden")
    assert "TOP SECRET PLAN" not in log_text


# ---------- File memory (D-62, FM-01, FM-02, FM-08, FM-09) ----------


def noted_files() -> list[tuple[str, str, str]]:
    """What memory.db holds about files: path, name, kind (there is no column for the text)."""
    with closing(memory._connect()) as database:
        return database.execute("SELECT path, name, kind FROM files").fetchall()


async def test_reading_a_file_notes_it_numbers_only(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FM-01 and FM-09: the full path is noted; the embedding is of the name and the text with secrets hidden, and
    the text itself is not in memory.db."""
    fake = FakeEmbedder()
    monkeypatch.setattr(memory, "embedder", lambda: fake)
    (sandbox / "unit3.txt").write_text("DBMS normalization\napi_key = sk-ant-abc123def456ghi789\n", encoding="utf-8")
    async with Client(mcp) as client:
        result = await client.call_tool("read_file", {"path": "unit3.txt"})
    assert result.is_error is False
    assert noted_files() == [(str(sandbox / "unit3.txt"), "unit3.txt", "text")]
    [([document], _purpose)] = fake.calls
    assert document.startswith("File name: unit3.txt\nDBMS normalization")
    assert "[secret hidden by Kairo]" in document and "sk-ant" not in document
    assert b"normalization" not in memory.memory_file().read_bytes()


async def test_the_name_is_noted_first_and_stop_keeps_the_embedding_out(
        sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FM-08 and D-31: read_file answers before the embedding; Stop pressed meanwhile means only the name stays."""
    waiting: list[Callable[[], None]] = []
    monkeypatch.setattr(files_server, "_later", waiting.append)
    monkeypatch.setattr(memory, "embedder", FakeEmbedder)
    async with Client(mcp) as client:
        result = await client.call_tool("read_file", {"path": "a.txt"})
    assert result.structured_content["content"] == "hello"
    assert noted_files() == [(str(sandbox / "a.txt"), "a.txt", "text")]  # the name, already
    killswitch.stop("panel")
    try:
        waiting[0]()  # the background step, after the stop
    finally:
        killswitch.resume("panel")
    with closing(memory._connect()) as database:
        assert database.execute("SELECT vector FROM files").fetchall() == [(None,)]


async def test_only_the_first_part_is_noted(sandbox: Path) -> None:
    """FM-02: reading on from line 500 is not a new note."""
    (sandbox / "long.txt").write_text("line\n" * 600, encoding="utf-8")
    async with Client(mcp) as client:
        await client.call_tool("read_file", {"path": "long.txt", "start_line": 500})
    assert noted_files() == []


async def test_memory_never_breaks_read_file(sandbox: Path, temporary_activity_log: Path,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """FM-08: a broken or locked memory is only logged ("skipped", the reason's name), and the text comes back."""
    def broken(*arguments: object, **options: object) -> int:
        raise TimeoutError("memory.db is locked")

    monkeypatch.setattr(memory, "note_file", broken)
    async with Client(mcp) as client:
        result = await client.call_tool("read_file", {"path": "a.txt"})
    assert result.is_error is False and result.structured_content["content"] == "hello"
    line = json.loads(temporary_activity_log.read_text(encoding="utf-8").splitlines()[-1])
    assert (line["event"], line["status"], line["reason"]) == ("file_memory", "skipped", "TimeoutError")
    assert "hello" not in temporary_activity_log.read_text(encoding="utf-8")


async def test_a_refused_read_is_not_noted(sandbox: Path) -> None:
    """FM-01: only a file that was really read."""
    async with Client(mcp) as client:
        result = await client.call_tool("read_file", {"path": r"C:\Windows\win.ini"})
    assert result.is_error is True and noted_files() == []


async def test_view_image_through_mcp_sends_facts_then_the_picture(sandbox: Path, temporary_activity_log: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """F-IMG-16 and F-IMG-01: two blocks for the brain (text, then a JPEG); the log never says what it shows."""
    monkeypatch.setattr(image_logic, "windows_ocr", lambda picture: [[Word("TOP-SECRET-PLAN", (5, 5, 90, 15))]])
    Image.new("RGB", (4000, 3000), "white").save(sandbox / "photo.jpg")
    async with Client(mcp) as client:
        result = await client.call_tool("view_image", {"path": "photo.jpg"})
    assert result.is_error is False
    facts, picture = result.content
    assert isinstance(facts, TextContent) and isinstance(picture, ImageContent)
    assert json.loads(facts.text)["sent_size"] == "1568x1176"
    assert "image_jpeg" not in facts.text
    assert picture.mime_type == "image/jpeg"
    log_text = temporary_activity_log.read_text(encoding="utf-8")
    line = json.loads(log_text.splitlines()[-1])
    assert (line["tool"], line["level"], line["status"], line["summary"]) == (
        "view_image", "READ", "ok", "image 1568x1176 (from 4000x3000), 0 secrets covered")
    assert "TOP-SECRET-PLAN" not in log_text


async def test_server_runs_as_a_real_stdio_process(temporary_activity_log: Path, temporary_data_dir: Path) -> None:
    """Start files_server.py as its own process, like Claude Code does through .mcp.json."""
    server = StdioServerParameters(
        command=sys.executable,
        args=[str(PROJECT_ROOT / "servers" / "files_server.py"), "--request", "test-question"],
        cwd=str(PROJECT_ROOT / "docs"),  # a different start folder must not matter (PS-11)
        # never write to the real log, journal or approvals
        env={"KAIRO_LOG_FILE": str(temporary_activity_log), "KAIRO_DATA_DIR": str(temporary_data_dir)},
    )
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
        result = await client.call_tool("list_folder", {"folder": r"C:\Windows"})
    assert len(tools) == len(LEVELS)
    assert result.is_error is True
    assert "Windows system folder" in result.content[0].text  # real settings: whole PC minus blocked areas


# ---------- In a voice call: one server answers every question (D-43, stage 3) ----------

CALL = "0123456789abcdef"


async def test_in_a_call_each_card_belongs_to_its_own_question(write_sandbox: Path, fake_windows: dict,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """WB-03: the same server makes both cards, and each carries the question that asked for it."""
    monkeypatch.setattr(files_server, "QUESTION", question_reader("kairo-files", ["files_server.py", "--call", CALL]))
    async with Client(mcp) as client:
        current_question.post(CALL, "question-1")
        await client.call_tool("delete_files", {"paths": ["Docs/notes.txt"]})
        current_question.post(CALL, "question-2")
        await client.call_tool("delete_files", {"paths": ["Docs/plan.txt"]})
    assert [ticket.request for ticket in approvals.waiting()] == ["question-1", "question-2"]


async def test_in_a_call_without_the_board_nothing_is_read(sandbox: Path, monkeypatch: pytest.MonkeyPatch,
                                                           temporary_activity_log: Path) -> None:
    """WB-04: refused before reading, so a private-data mark (D-37) can never be lost."""
    monkeypatch.setattr(files_server, "QUESTION", question_reader("kairo-files", ["files_server.py", "--call", CALL]))
    async with Client(mcp) as client:
        result = await client.call_tool("read_file", {"path": str(sandbox / "a.txt")})
    assert result.is_error is True
    assert "did nothing" in result.content[0].text and "hello" not in result.content[0].text
    assert '"read_file"' not in temporary_activity_log.read_text(encoding="utf-8")  # it never ran


async def test_a_real_server_in_a_call_reads_the_board(temporary_activity_log: Path, temporary_data_dir: Path) -> None:
    """WB-03: started the way a call's brain starts it ("--call"), it reads each question from the board."""
    server = StdioServerParameters(
        command=sys.executable,
        args=[str(PROJECT_ROOT / "servers" / "files_server.py"), "--call", CALL, "--session", "chat-A"],
        cwd=str(PROJECT_ROOT / "docs"),
        env={"KAIRO_LOG_FILE": str(temporary_activity_log), "KAIRO_DATA_DIR": str(temporary_data_dir)},
    )
    async with Client(server) as client:
        before = await client.call_tool("read_file", {"path": r"C:\Windows\win.ini"})
        current_question.post(CALL, "question-1")
        after = await client.call_tool("read_file", {"path": r"C:\Windows\win.ini"})
    assert "did nothing" in before.content[0].text  # no question on the board yet: refused first
    assert "Windows system folder" in after.content[0].text  # the board was read: on to the usual path check
