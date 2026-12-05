"""Integration tests: talk to desktop_server through MCP, like Claude Code does (DK-08).

The parts that touch Windows are fakes (tests/conftest.py), so no app opens and nothing changes.
"""

import json
import sys
from pathlib import Path

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from agent import approvals, installed_apps, killswitch, taint
from agent.installed_apps import Program
from config import PROJECT_ROOT
from servers import app_windows, chrome_window, desktop_logic, desktop_server, keyboard
from servers.desktop_server import mcp

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_every_tool_that_changes_something_is_write() -> None:
    """DK-08: eight WRITE tools, two READ tools (list_windows, D-46; list_installed_apps, D-55) and one DANGEROUS
    tool (uninstall_app, D-55); open_app's description lists the apps from config.py."""
    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert sorted(tools) == ["list_installed_apps", "list_windows", "lock_screen", "media_control", "open_app",
                             "open_file", "set_volume", "show_in_explorer", "switch_window", "type_text",
                             "uninstall_app"]
    levels = {name: tool.meta["kairo_level"] for name, tool in tools.items()}
    assert levels == {**dict.fromkeys(tools, "WRITE"), "list_windows": "READ", "list_installed_apps": "READ",
                      "uninstall_app": "DANGEROUS"}
    readers = {"list_windows", "list_installed_apps"}
    assert all(tool.annotations.read_only_hint is (name in readers) for name, tool in tools.items())
    assert all(tool.annotations.destructive_hint is (name == "uninstall_app") for name, tool in tools.items())
    assert "VS Code" in tools["open_app"].description and "WhatsApp" in tools["open_app"].description


async def test_uninstall_app_through_mcp_only_makes_a_card(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                           temporary_activity_log: Path) -> None:
    """UN-04 through MCP: the brain gets "needs_approval" and a ticket; the log says "waiting"; nothing starts
    (conftest's launch() would fail the test)."""
    exe = tmp_path / "Grammarly" / "Uninstall.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    grammarly = Program("Grammarly for Windows", "Grammarly", "1.2.3", r"HKCU\Uninstall\Grammarly", f'"{exe}"', None)
    monkeypatch.setattr(installed_apps, "programs", lambda: [grammarly])
    async with Client(mcp) as client:
        listed = await client.call_tool("list_installed_apps", {"name_contains": "grammarly"})
        asked = await client.call_tool("uninstall_app", {"name": "grammarly"})
    assert listed.structured_content["programs"][0]["can_uninstall"] is True
    assert asked.structured_content["needs_approval"] is True
    assert asked.structured_content["waiting_for"] == "Uninstall Grammarly for Windows"
    ticket = approvals.get(asked.structured_content["ticket"])
    assert ticket is not None and ticket.status == "waiting"
    line = json.loads(temporary_activity_log.read_text(encoding="utf-8").splitlines()[-1])
    assert (line["tool"], line["level"], line["status"]) == ("uninstall_app", "DANGEROUS", "waiting")
    assert line["summary"] == f"card {ticket.id}: Uninstall Grammarly for Windows"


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
             "open_file": {"path": downloads, "dry_run": True}}  # sandbox/ is not on GitHub (D-49)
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


async def test_window_titles_mark_the_question_private_and_never_reach_the_log(
        monkeypatch: pytest.MonkeyPatch, temporary_activity_log: Path) -> None:
    """DK-22 (D-46, D-37): titles hold private names, so the browser must then ask before new sites."""
    window = app_windows.AppWindow(7, "Visual Studio Code", "secret-plan.md - kairo - Visual Studio Code", False)
    raised: list[int] = []
    monkeypatch.setattr(app_windows, "open_windows", lambda: [window])
    monkeypatch.setattr(chrome_window, "raise_window", lambda handle: raised.append(handle) or True)
    for question, (tool, arguments) in {"q-list": ("list_windows", {}),
                                        "q-switch": ("switch_window", {"to": "kairo"})}.items():
        monkeypatch.setattr(desktop_server, "QUESTION", lambda question=question: question)
        assert not taint.is_private(question, None)
        async with Client(mcp) as client:
            result = await client.call_tool(tool, arguments)
        assert result.is_error is False and taint.is_private(question, None)
    assert raised == [7]
    log = temporary_activity_log.read_text(encoding="utf-8")
    assert "secret-plan" not in log
    summaries = [json.loads(line)["summary"] for line in log.splitlines()]
    assert summaries == ["1 windows", "showed Visual Studio Code"]


async def test_typed_text_never_reaches_the_log(monkeypatch: pytest.MonkeyPatch, temporary_activity_log: Path) -> None:
    """DK-25 through MCP: the log has the length and the app, never the text or the window's title."""
    window = app_windows.AppWindow(9, "Notepad", "diary.txt - Notepad", False, "notepad.exe", "Notepad")
    typed: list[str] = []
    monkeypatch.setattr(app_windows, "open_windows", lambda: [window])
    monkeypatch.setattr(chrome_window, "raise_window", lambda handle: True)
    monkeypatch.setattr(keyboard, "foreground_window", lambda: 9)
    monkeypatch.setattr(keyboard, "focused_spot", lambda: keyboard.Spot(keyboard.EDIT, "", "Text editor", False))
    monkeypatch.setattr(keyboard, "send_text", typed.append)
    async with Client(mcp) as client:
        result = await client.call_tool("type_text", {"to": "notepad", "text": "my secret crush is Riya"})
    assert result.is_error is False and "".join(typed) == "my secret crush is Riya"
    line = json.loads(temporary_activity_log.read_text(encoding="utf-8").splitlines()[-1])
    assert line["args"]["text"] == "<23 characters>" and line["summary"] == "typed 23 characters into Notepad"
    assert "Riya" not in temporary_activity_log.read_text(encoding="utf-8")
    assert "diary" not in temporary_activity_log.read_text(encoding="utf-8")
