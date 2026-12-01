"""Integration tests: talk to browser_server through MCP, like Claude Code does (BR-15, BR-16, BR-18).

Chrome is a FakeChrome (tests/fakes.py). One test starts the server as a real stdio process.
"""

import json
import sys
from pathlib import Path

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from agent import killswitch
from config import PROJECT_ROOT
from servers.browser_server import mcp
from tests.fakes import FakeChrome, field

pytestmark = pytest.mark.anyio
PAGE = "https://www.youtube.com/results?search_query=x"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def chrome(monkeypatch: pytest.MonkeyPatch) -> FakeChrome:
    fake = FakeChrome().install(monkeypatch)
    fake.page(PAGE, "x - YouTube", "", [field("e1", field_name="search_query", placeholder="Search")])
    return fake


async def test_every_tool_and_its_level() -> None:
    """BR-18: thirteen tools; only hand_over makes a card by itself, so it is DANGEROUS."""
    async with Client(mcp) as client:
        tools = {tool.name: tool.meta["kairo_level"] for tool in (await client.list_tools()).tools}
    assert tools == {"browser_profiles": "READ", "browser_tabs": "READ", "browser_read": "READ",
                     "browser_open": "WRITE", "browser_search": "WRITE", "browser_click": "WRITE",
                     "browser_type": "WRITE", "browser_scroll": "WRITE", "browser_switch_tab": "WRITE",
                     "browser_show": "WRITE", "browser_media": "WRITE", "browser_close": "WRITE",
                     "browser_hand_over": "DANGEROUS"}


async def test_show_and_media_through_mcp(chrome: FakeChrome, temporary_activity_log: Path) -> None:
    """BR-30, BR-31: the new tools answer through MCP, and the log says what happened in a few words."""
    chrome.page("https://www.youtube.com/watch?v=abc", "A song - YouTube", "", media={"time": 0, "duration": 245})
    async with Client(mcp) as client:
        await client.call_tool("browser_open", {"url": "https://www.youtube.com/watch?v=abc"})
        shown = await client.call_tool("browser_show", {"tab": 1, "dry_run": True})
        played = await client.call_tool("browser_media", {"tab": 1, "action": "play"})
    assert shown.structured_content["would_show"] == 1 and chrome.did("show") == []
    assert played.structured_content["playing"] is True
    summaries = [json.loads(line)["summary"] for line in temporary_activity_log.read_text(encoding="utf-8").splitlines()]
    assert summaries[-2:] == ["dry run: show tab 1", "play in tab 1: playing"]


async def test_search_and_switch_through_mcp(chrome: FakeChrome, temporary_activity_log: Path) -> None:
    """BR-16, BR-32, BR-33: the searched words never reach the log, only how many; a switch logs the site."""
    chrome.page("https://www.youtube.com/", "YouTube", "", [field("e1", field_name="search_query", placeholder="Search")])
    chrome.own_tab("https://web.whatsapp.com/", "(5) WhatsApp")
    async with Client(mcp) as client:
        searched = await client.call_tool("browser_search", {"url": "https://www.youtube.com/", "text": "my secret song"})
        switched = await client.call_tool("browser_switch_tab", {"to": "whatsapp"})
    assert searched.is_error is False and switched.structured_content["site"] == "web.whatsapp.com"
    log = temporary_activity_log.read_text(encoding="utf-8")
    assert "my secret song" not in log and "(5) WhatsApp" not in log
    summaries = [json.loads(line)["summary"] for line in log.splitlines()]
    assert summaries[-2:] == ["typed 14 characters + Enter", "switched to tab 1 of 2 (web.whatsapp.com)"]


async def test_typed_text_never_reaches_the_log(chrome: FakeChrome, temporary_activity_log: Path) -> None:
    """BR-16: the log keeps only how long the text was."""
    async with Client(mcp) as client:
        await client.call_tool("browser_open", {"url": PAGE})
        result = await client.call_tool("browser_type", {"tab": 1, "ref": "e1", "text": "my message"})
    assert result.is_error is False and chrome.did("type")[0]["text"] == "my message"
    log = temporary_activity_log.read_text(encoding="utf-8")
    assert "my message" not in log
    line = json.loads(log.splitlines()[-1])
    assert line["args"]["text"] == "<10 characters>" and line["summary"] == "typed 10 characters"


async def test_nothing_runs_while_stopped(chrome: FakeChrome) -> None:
    """BR-15"""
    killswitch.stop("panel")
    async with Client(mcp) as client:
        result = await client.call_tool("browser_open", {"url": PAGE})
    assert result.is_error is True and "Kairo is stopped" in result.content[0].text
    assert chrome.calls == []


async def test_server_runs_as_a_real_stdio_process(temporary_activity_log: Path, temporary_data_dir: Path) -> None:
    """The real server process starts and answers; with no Chrome connected it says how to fix that."""
    server = StdioServerParameters(
        command=sys.executable, args=[str(PROJECT_ROOT / "servers" / "browser_server.py"), "--request", "q1"],
        env={"KAIRO_LOG_FILE": str(temporary_activity_log), "KAIRO_DATA_DIR": str(temporary_data_dir)},
    )
    async with Client(server) as client:
        result = await client.call_tool("browser_profiles", {})
    assert result.structured_content["profiles"] == []
    assert "No Chrome profile with the Kairo extension" in result.structured_content["note"]
