"""Integration tests: talk to files_server through MCP, like Claude Code does.

In-process tests point the server at a tmp_path sandbox (never the real one).
The stdio test starts the server as a real separate process, exactly like
Claude Code, and only sends a call that is refused, so it touches nothing.
"""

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


async def test_server_offers_three_read_tools() -> None:
    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert set(tools) == {"list_folder", "file_info", "search_files"}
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


async def test_server_runs_as_a_real_stdio_process() -> None:
    """Start files_server.py as its own process, like Claude Code does through .mcp.json."""
    server = StdioServerParameters(
        command=sys.executable,
        args=[str(PROJECT_ROOT / "servers" / "files_server.py")],
        cwd=str(PROJECT_ROOT / "docs"),  # a different start folder must not matter (PS-11)
    )
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
        result = await client.call_tool("list_folder", {"folder": r"C:\Windows"})
    assert len(tools) == 3
    assert result.is_error is True
    assert "Windows system folder" in result.content[0].text  # real settings: whole PC minus blocked areas
