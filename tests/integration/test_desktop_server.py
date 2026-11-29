"""Integration tests: talk to desktop_server through MCP, like Claude Code does (DK-08).

The parts that touch Windows are fakes (tests/conftest.py), so no app opens and nothing changes.
"""

import json
import sys
from pathlib import Path

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from agent import killswitch
from config import PROJECT_ROOT
from servers import desktop_logic
from servers.desktop_server import mcp

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_every_tool_is_write() -> None:
    """DK-08: six WRITE tools; open_app's description lists the apps from config.py."""
    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert sorted(tools) == ["lock_screen", "media_control", "open_app", "open_file", "set_volume",
                             "show_in_explorer"]
    assert {tool.meta["kairo_level"] for tool in tools.values()} == {"WRITE"}
    assert all(tool.annotations.read_only_hint is False for tool in tools.values())
    assert "VS Code" in tools["open_app"].description and "WhatsApp" in tools["open_app"].description


async def test_open_app_through_mcp_is_logged(monkeypatch: pytest.MonkeyPatch, temporary_activity_log: Path) -> None:
    started: list[str] = []
    monkeypatch.setattr(desktop_logic, "start_app", started.append)
    async with Client(mcp) as client:
        result = await client.call_tool("open_app", {"name": "notepad"})
    assert result.structured_content == {"dry_run": False, "opened": "Notepad"}
    assert started == ["Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"]
    line = json.loads(temporary_activity_log.read_text(encoding="utf-8").splitlines()[-1])
    assert (line["server"], line["tool"], line["level"], line["summary"]) == (
        "kairo-desktop", "open_app", "WRITE", "opened Notepad")


async def test_nothing_runs_while_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    """DK-08 and K-04: the kill switch stops desktop tools too."""
    started: list[str] = []
    monkeypatch.setattr(desktop_logic, "start_app", started.append)
    killswitch.stop("panel")
    async with Client(mcp) as client:
        result = await client.call_tool("open_app", {"name": "notepad"})
    assert result.is_error is True and "Kairo is stopped" in result.content[0].text
    assert started == []


async def test_server_runs_as_a_real_stdio_process(temporary_activity_log: Path, temporary_data_dir: Path) -> None:
    """Start desktop_server.py as its own process, and only ask for a dry run (nothing changes)."""
    server = StdioServerParameters(
        command=sys.executable, args=[str(PROJECT_ROOT / "servers" / "desktop_server.py")],
        env={"KAIRO_LOG_FILE": str(temporary_activity_log), "KAIRO_DATA_DIR": str(temporary_data_dir)},
    )
    async with Client(server) as client:
        result = await client.call_tool("open_app", {"name": "Calculator", "dry_run": True})
    assert result.structured_content == {"dry_run": True, "would_open": "Calculator"}


async def test_every_tool_works_through_mcp(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every tool, called the way the brain calls it. set_volume's argument is named "level", like
    run_tool's own permission level: the real brain found that clash (DEVLOG 2026-11-28)."""
    monkeypatch.setattr(desktop_logic, "read_volume", lambda: (45, False))
    downloads = str(Path.home() / "Downloads")  # dry runs only: nothing opens
    calls = {"open_app": {"name": "Notepad", "dry_run": True}, "set_volume": {"level": 30, "dry_run": True},
             "media_control": {"action": "next", "dry_run": True}, "lock_screen": {"dry_run": True},
             "show_in_explorer": {"path": downloads, "dry_run": True},
             "open_file": {"path": str(PROJECT_ROOT / "sandbox"), "dry_run": True}}
    async with Client(mcp) as client:
        results = {name: await client.call_tool(name, arguments) for name, arguments in calls.items()}
    errors = {name: result.is_error for name, result in results.items()}
    assert errors == {**dict.fromkeys(calls, False), "open_file": True}  # a folder: "use show_in_explorer"
    assert "Use show_in_explorer" in results["open_file"].content[0].text  # a clear reason, not a crash
    assert results["set_volume"].structured_content["volume_after"] == 30
    assert results["show_in_explorer"].structured_content == {"dry_run": True, "would_show": {"folder": downloads}}


async def test_show_in_explorer_through_mcp_is_logged(monkeypatch: pytest.MonkeyPatch,
                                                     temporary_activity_log: Path) -> None:
    """DK-10 through MCP: Explorer gets the exact folder; the log says what was shown."""
    shown: list[str] = []
    monkeypatch.setattr(desktop_logic, "launch_explorer", shown.append)
    downloads = Path.home() / "Downloads"
    async with Client(mcp) as client:
        result = await client.call_tool("show_in_explorer", {"path": str(downloads)})
    assert result.is_error is False and shown == [f'"{downloads}"']
    line = json.loads(temporary_activity_log.read_text(encoding="utf-8").splitlines()[-1])
    assert (line["tool"], line["level"], line["summary"]) == ("show_in_explorer", "WRITE", f"showed {downloads}")
