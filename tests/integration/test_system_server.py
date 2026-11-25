"""Integration tests: talk to system_server through MCP, like Claude Code does. Cases S-SV in TEST_CASES.md.

Every tool only looks at the laptop, so these tests can use the real numbers safely.
"""

import json
import sys
from pathlib import Path

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from config import PROJECT_ROOT
from servers.system_server import mcp

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_server_offers_four_read_tools() -> None:
    """S-SV-01: every tool is marked READ, so it can never be mistaken for one that changes things."""
    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert set(tools) == {"battery", "cpu_memory_usage", "top_processes", "disk_space"}
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.meta == {"kairo_level": "READ"}


async def test_each_call_writes_one_log_line(temporary_activity_log: Path) -> None:
    """S-SV-02 and L-06: same log format as the files server (shared tool_runner.py)."""
    async with Client(mcp) as client:
        result = await client.call_tool("disk_space", {})
        await client.call_tool("top_processes", {"sort_by": "speed"})
    assert result.is_error is False
    ok, error = [json.loads(line) for line in temporary_activity_log.read_text(encoding="utf-8").splitlines()]
    assert (ok["server"], ok["tool"], ok["level"], ok["status"]) == ("kairo-system", "disk_space", "READ", "ok")
    assert "GB free" in ok["summary"]
    assert error["status"] == "error" and "sort_by must be" in error["summary"]


async def test_bad_argument_reaches_the_model_as_a_clear_error() -> None:
    """S-SV-03: not a crash: the model gets is_error=True and what to fix."""
    async with Client(mcp) as client:
        result = await client.call_tool("top_processes", {"limit": 99})
    assert result.is_error is True
    assert "between 1 and 25" in result.content[0].text


async def test_server_runs_as_a_real_stdio_process(temporary_activity_log: Path) -> None:
    """S-SV-04: start system_server.py as its own process, exactly like the brain does."""
    server = StdioServerParameters(
        command=sys.executable,
        args=[str(PROJECT_ROOT / "servers" / "system_server.py")],
        cwd=str(PROJECT_ROOT / "docs"),  # a different start folder must not matter
        env={"KAIRO_LOG_FILE": str(temporary_activity_log)},  # never write to the real log
    )
    async with Client(server) as client:
        result = await client.call_tool("cpu_memory_usage", {})
    assert result.is_error is False
    assert 0 <= result.structured_content["cpu_percent"] <= 100
