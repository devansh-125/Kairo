"""Shared by every Kairo MCP server: run one tool, log it, and turn expected errors into clear messages.

Layer 2 (MCP servers). Every tool call of every server goes through run_tool(), so all
servers log the same way (one line in logs/activity.jsonl) and the model always gets a
readable error instead of a crash. A DANGEROUS tool only asks for my approval (D-25),
so its log line says "waiting", never "ok".
"""

import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from agent import current_question, killswitch
from agent.activity_log import log_event
from servers.path_safety import PathNotAllowedError

# When this server process started. Each question (or each voice call, D-43) starts its own servers,
# so a server that started before the latest kill-switch press belongs to stopped work (D-31).
STARTED = datetime.now()
STALE_SERVER = "This question was stopped by the kill switch, so nothing was done. Ask again."

# Hints for the client (like Claude Code). Only hints: Kairo's own rules still decide (D-25).
# READ tools only look. WRITE tools change something that can be undone.
# DANGEROUS tools never act: they make an approval ticket that only I can approve.
READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
READ_LEVEL = {"kairo_level": "READ"}
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
WRITE_LEVEL = {"kairo_level": "WRITE"}
DANGEROUS = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False)
DANGEROUS_LEVEL = {"kairo_level": "DANGEROUS"}

# Arguments the log never shows, only their length: text typed into a web page may be private (D-37), and so are
# a fact Kairo remembers about me and what I look for in that memory (D-61).
PRIVATE_ARGUMENTS = {"text", "fact", "query"}


def run_tool(server: str, function: Callable[..., dict[str, Any]], level: str,
             summarize: Callable[[dict[str, Any]], str], /, **arguments: Any) -> dict[str, Any]:
    """Run one logic function and write one line to the activity log.

    The "/" makes the first four positional-only, so a tool's own argument may have any name:
    set_volume's "level" once clashed with the permission level here (DEVLOG 2026-11-28).

    `summarize` turns the result into a few words for the log (never file contents).
    A refused path becomes "refused"; other expected errors (ValueError, OSError) become
    "error". Both reach the model as a ToolError with a clear message. A result that
    needs my approval is logged as "waiting". While the kill switch is on, nothing runs: "stopped".
    """
    started = time.monotonic()

    def log(status: str, summary: str) -> None:
        milliseconds = round((time.monotonic() - started) * 1000)
        shown = {name: f"<{len(value)} characters>" if name in PRIVATE_ARGUMENTS and isinstance(value, str) else value
                 for name, value in arguments.items()}
        log_event("tool", server=server, tool=function.__name__, level=level, args=shown,
                  status=status, summary=summary, ms=milliseconds)

    if killswitch.stopped_since(STARTED):  # the kill switch: no tool runs, whatever it is (D-31)
        current = killswitch.state()
        reason = killswitch.message(current) if current.stopped else STALE_SERVER
        log("stopped", reason)
        raise ToolError(reason)
    try:
        result = function(**arguments)
    except PathNotAllowedError as error:
        log("refused", str(error))
        raise ToolError(str(error)) from error
    except (ValueError, OSError) as error:  # FileToolError and SystemToolError are ValueErrors
        log("error", str(error))
        raise ToolError(str(error)) from error
    except Exception as error:  # a bug in Kairo: still logged, and the AI gets a reason, not just "error"
        reason = f"Kairo hit an unexpected problem ({type(error).__name__}: {error}). Nothing more was done."
        log("error", reason)
        raise ToolError(reason) from error
    log("waiting" if result.get("needs_approval") else "ok", summarize(result))
    return result


def option_from(arguments: list[str], name: str) -> str:
    """The value after "--name" in the command line, or "" (started by hand)."""
    flag = f"--{name}"
    return arguments[arguments.index(flag) + 1] if flag in arguments[:-1] else ""


def question_reader(server: str, arguments: list[str]) -> Callable[[], str]:
    """How a server learns which question a tool call belongs to (D-25, D-32, D-37).

    "--request <id>": the server lives for one question, so the id never changes.
    "--call <id>": a voice call, where one set of servers answers every question (D-43): the id is
    read from the call's board at each tool call. If the board cannot be read, the tool is logged and
    refused before it does anything, because a lost id would hide a card or lose a private-data mark.
    "" when started by hand (the MCP Inspector, tests).
    """
    call = option_from(arguments, "call")
    if not call:
        request = option_from(arguments, "request")
        return lambda: request

    def from_the_board() -> str:
        try:
            return current_question.current(call)
        except current_question.NoQuestion as error:
            log_event("tool", server=server, status="error", summary=str(error))
            raise ToolError(str(error)) from error

    return from_the_board
