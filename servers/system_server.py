"""system_server: Kairo's MCP server for information about this laptop.

Layer 2 (MCP server). Thin wrappers only: each tool calls one plain function in
system_logic.py through run_tool() (tool_runner.py), which logs the call and turns
expected errors into clear messages. Every tool is READ: it only looks, never changes.
Talks over stdio only, never a network port.

Try it by hand:   uv run mcp dev servers/system_server.py
"""

import sys
from pathlib import Path
from typing import Any

# MCP starts this file directly, so Python only knows the servers/ folder.
# Add the kairo folder, so "from servers import ..." works.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp.server.mcpserver import MCPServer  # noqa: E402

from servers import system_logic  # noqa: E402
from servers.tool_runner import READ, READ_LEVEL, run_tool  # noqa: E402

SERVER_NAME = "kairo-system"

mcp = MCPServer(
    name=SERVER_NAME,
    instructions=(
        "Kairo's system tools. They only LOOK at this laptop: battery, CPU and memory use, "
        "the programs using the most, and free disk space. They never change anything."
    ),
)


def _summarize(result: dict[str, Any]) -> str:
    """A few words for the log, like 'CPU 12%, memory 61%'."""
    if "programs" in result:
        return f"top {len(result['programs'])} by {result['sort_by']}"
    if "drives" in result:
        return ", ".join(f"{drive['drive'][:2]} {drive['free_gb']} GB free" for drive in result["drives"])  # "C:"
    if "cpu_percent" in result:
        return f"CPU {result['cpu_percent']}%, memory {result['memory_percent']}%"
    if result.get("has_battery"):
        return f"{result['percent']}%, {result['status']}"
    return "no battery"


@mcp.tool(annotations=READ, meta=READ_LEVEL)
def battery() -> dict[str, Any]:
    """Battery level in percent, whether the charger is plugged in ("charging", "full" or
    "on battery"), and on battery, Windows' estimate of the minutes left."""
    return run_tool(SERVER_NAME, system_logic.battery, "READ", _summarize)


@mcp.tool(annotations=READ, meta=READ_LEVEL)
def cpu_memory_usage() -> dict[str, Any]:
    """How busy the processor is right now (percent, measured over half a second) and how much
    memory (RAM) is used and free, in GB. Use it for "is my laptop busy?" or "how much RAM is free?"."""
    return run_tool(SERVER_NAME, system_logic.cpu_memory_usage, "READ", _summarize)


@mcp.tool(annotations=READ, meta=READ_LEVEL)
def top_processes(sort_by: str = "memory", limit: int = 10) -> dict[str, Any]:
    """The programs using the most memory or CPU right now, like Task Manager.

    sort_by: "memory" (default) or "cpu".
    limit: 1 to 25 programs.
    Processes with the same name are added together (Chrome's 30 processes = one program),
    with "processes" saying how many. cpu_percent is a share of the whole processor.
    Use it for "why is my laptop slow?" or "what is using my memory?".
    """
    return run_tool(SERVER_NAME, system_logic.top_processes, "READ", _summarize, sort_by=sort_by, limit=limit)


@mcp.tool(annotations=READ, meta=READ_LEVEL)
def disk_space() -> dict[str, Any]:
    """Total, used and free space in GB for every drive (C:, D:, USB sticks)."""
    return run_tool(SERVER_NAME, system_logic.disk_space, "READ", _summarize)


if __name__ == "__main__":
    mcp.run("stdio")
