"""Shared by every Kairo MCP server: run one tool, log it, and turn expected errors into clear messages.

Layer 2 (MCP servers). Every tool call of every server goes through run_tool(), so all
servers log the same way (one line in logs/activity.jsonl) and the model always gets a
readable error instead of a crash. In Phase 3, permission checks will live here too:
one place for all servers.
"""

import time
from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from agent.activity_log import log_event
from servers.path_safety import PathNotAllowedError

# READ tools only look. These hints tell the client (like Claude Code) that they change nothing.
READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
READ_LEVEL = {"kairo_level": "READ"}


def run_tool(server: str, function: Callable[..., dict[str, Any]], level: str,
             summarize: Callable[[dict[str, Any]], str], **arguments: Any) -> dict[str, Any]:
    """Run one logic function and write one line to the activity log.

    `summarize` turns the result into a few words for the log (never file contents).
    A refused path becomes "refused"; other expected errors (ValueError, OSError) become
    "error". Both reach the model as a ToolError with a clear message.
    """
    started = time.monotonic()

    def log(status: str, summary: str) -> None:
        milliseconds = round((time.monotonic() - started) * 1000)
        log_event("tool", server=server, tool=function.__name__, level=level, args=arguments,
                  status=status, summary=summary, ms=milliseconds)

    try:
        result = function(**arguments)
    except PathNotAllowedError as error:
        log("refused", str(error))
        raise ToolError(str(error)) from error
    except (ValueError, OSError) as error:  # FileToolError and SystemToolError are ValueErrors
        log("error", str(error))
        raise ToolError(str(error)) from error
    log("ok", summarize(result))
    return result
