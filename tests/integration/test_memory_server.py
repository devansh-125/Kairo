"""Integration tests: talk to memory_server through MCP, like Claude Code and the own loop do (D-61).
Cases MEM-14 to MEM-17 in TEST_CASES.md. Embeddings are off (tests/conftest.py), so search is by words.
"""

import json
import sys
from pathlib import Path

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from agent import brain, loop, taint
from config import PROJECT_ROOT
from servers import memory_server
from servers.memory_server import mcp

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def log_lines(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


async def test_four_tools_with_their_levels() -> None:
    """MEM-16"""
    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert {name: tool.meta["kairo_level"] for name, tool in tools.items()} == {
        "remember": "WRITE", "search_memory": "READ", "show_profile": "READ", "forget": "WRITE"}
    assert tools["search_memory"].annotations.read_only_hint is True
    assert tools["forget"].annotations.read_only_hint is False


async def test_facts_and_queries_never_reach_the_log(temporary_activity_log: Path) -> None:
    """MEM-15: the log has lengths and numbers only."""
    async with Client(mcp) as client:
        await client.call_tool("remember", {"fact": "My salary is paid on the 1st"})
        found = await client.call_tool("search_memory", {"query": "salary"})
        await client.call_tool("forget", {"number": 1})
    assert found.structured_content["facts"][0]["fact"] == "My salary is paid on the 1st"
    lines = log_lines(temporary_activity_log)
    assert [line["summary"] for line in lines] == ["saved fact #1", "1 facts, 0 files (words)", "forgot fact #1"]
    assert lines[0]["args"]["fact"] == "<28 characters>" and lines[1]["args"]["query"] == "<6 characters>"
    assert "salary" not in temporary_activity_log.read_text(encoding="utf-8")


async def test_reading_memory_marks_the_question_private(monkeypatch: pytest.MonkeyPatch) -> None:
    """MEM-14: memory is private data, so later typing and new sites need a card (D-37)."""
    monkeypatch.setattr(memory_server, "QUESTION", lambda: "req-1")
    async with Client(mcp) as client:
        await client.call_tool("show_profile", {})
    assert taint.is_private("req-1", None)
    assert not taint.is_private("req-1", None, ignoring=(taint.READ_MEMORY,))  # remembering ignores it (MEM-13)


async def test_a_secret_reaches_the_model_as_a_clear_refusal() -> None:
    """MEM-04 through MCP: is_error, and what to do instead."""
    async with Client(mcp) as client:
        result = await client.call_tool("remember", {"fact": "My PIN is 4821"})
    assert result.is_error is True and "Credential Manager" in result.content[0].text


def test_both_brains_get_the_memory_server() -> None:
    """MEM-17"""
    assert brain.SERVERS["kairo-memory"] == PROJECT_ROOT / "servers" / "memory_server.py"
    assert "kairo-memory" in loop.LOOP_SERVERS and "kairo-memory" in loop.server_specs("req-1", "s1")


async def test_server_runs_as_a_real_stdio_process(temporary_activity_log: Path, temporary_data_dir: Path) -> None:
    """MEM-16: started as its own program, like the brains do, with the question and conversation ids."""
    server = StdioServerParameters(
        command=sys.executable,
        args=[str(PROJECT_ROOT / "servers" / "memory_server.py"), "--request", "req-9", "--session", "s9"],
        cwd=str(PROJECT_ROOT / "docs"),
        env={"KAIRO_LOG_FILE": str(temporary_activity_log), "KAIRO_DATA_DIR": str(temporary_data_dir),
             "KAIRO_EMBEDDINGS": "off"},  # never the real Ollama, journal or approvals
    )
    async with Client(server) as client:
        saved = await client.call_tool("remember", {"fact": "My bike is a blue Activa"})
        shown = await client.call_tool("show_profile", {})
    assert saved.structured_content["remembered"] == 1
    assert shown.structured_content["facts"][0]["fact"] == "My bike is a blue Activa"
    assert taint.is_private("req-9", "s9")  # the server read its ids from the command line
