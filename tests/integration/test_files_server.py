"""Integration tests: talk to files_server through MCP, like Claude Code does.

In-process tests point the server at a tmp_path sandbox (never the real one).
The stdio test starts the server as a real separate process, exactly like
Claude Code, and only sends a call that is refused, so it touches nothing.
"""

import json
import sys
from pathlib import Path

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from config import PROJECT_ROOT
from servers import files_logic
from servers.files_server import mcp

pytestmark = pytest.mark.anyio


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


async def test_server_offers_four_read_tools() -> None:
    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert set(tools) == {"list_folder", "file_info", "search_files", "read_file"}
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.meta == {"kairo_level": "READ"}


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


async def test_server_runs_as_a_real_stdio_process(temporary_activity_log: Path) -> None:
    """Start files_server.py as its own process, like Claude Code does through .mcp.json."""
    server = StdioServerParameters(
        command=sys.executable,
        args=[str(PROJECT_ROOT / "servers" / "files_server.py")],
        cwd=str(PROJECT_ROOT / "docs"),  # a different start folder must not matter (PS-11)
        env={"KAIRO_LOG_FILE": str(temporary_activity_log)},  # never write to the real log
    )
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
        result = await client.call_tool("list_folder", {"folder": r"C:\Windows"})
    assert len(tools) == 4
    assert result.is_error is True
    assert "Windows system folder" in result.content[0].text  # real settings: whole PC minus blocked areas
