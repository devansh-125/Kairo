"""desktop_server: Kairo's MCP server for the desktop: open apps, volume, media keys, lock (D-33),
show a folder in File Explorer and open a safe file (D-34).

Layer 2 (MCP server). Thin wrappers only: each tool calls one plain function in
desktop_logic.py through run_tool() (tool_runner.py), which logs the call, refuses while the
kill switch is on, and turns expected errors into clear messages. Stdio only, never a network port.
Every tool is WRITE (it changes something small and can be set back) and has dry_run.

Try it by hand:   uv run mcp dev servers/desktop_server.py
"""

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

# MCP starts this file directly, so Python only knows the servers/ folder. Add the kairo folder.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp.server.mcpserver import MCPServer  # noqa: E402

from servers import desktop_logic  # noqa: E402
from servers.tool_runner import WRITE, WRITE_LEVEL, run_tool  # noqa: E402

SERVER_NAME = "kairo-desktop"

mcp = MCPServer(
    name=SERVER_NAME,
    instructions=("Kairo's desktop tools: open an app from a fixed list, set the volume, press media keys "
                  "(play/pause, next, previous), lock the screen, show any folder (or a file, selected) in "
                  "File Explorer, and open documents, pictures, music and video in their usual app. They "
                  "never run commands, programs or scripts. Use full paths like \"C:\\Users\\Acer\\Downloads\"."),
)


def _safely(function: Callable[..., dict[str, Any]], **arguments: Any) -> dict[str, Any]:
    """Run one logic function through the shared runner: logged, kill switch, clear errors."""
    return run_tool(SERVER_NAME, function, "WRITE", _summarize, **arguments)


def _summarize(result: dict[str, Any]) -> str:
    """A few words for the log, like 'opened VS Code' or 'volume 45 -> 30'."""
    prefix = "dry run: " if result.get("dry_run") else ""
    if "volume_after" in result:
        return f"{prefix}volume {result['volume_before']} -> {result['volume_after']}"
    shown = result.get("shown") or result.get("would_show")
    if shown:
        return f"{prefix}showed {shown['folder']}" + (f", {shown['selected']} selected" if "selected" in shown else "")
    for key in ("opened", "would_open", "pressed", "would_press"):
        if key in result:
            return f"{prefix}{key.replace('would_', '')} {result[key]}"
    return f"{prefix}locked the screen"


# The description lists the app names from config.py, so it is built here (an f-string is not a docstring).
OPEN_APP_DESCRIPTION = (
    f"Open an app. Only these names work (any letter case): {', '.join(desktop_logic.app_names())}.\n\n"
    "name: one name from that list. Paths, commands and other apps are refused.\n"
    "dry_run: only say what would open."
)


@mcp.tool(annotations=WRITE, meta=WRITE_LEVEL, description=OPEN_APP_DESCRIPTION)
def open_app(name: str, dry_run: bool = False) -> dict[str, Any]:
    """Open one app from the fixed list in config.py (the AI sees OPEN_APP_DESCRIPTION)."""
    return _safely(desktop_logic.open_app, name=name, dry_run=dry_run)


@mcp.tool(annotations=WRITE, meta=WRITE_LEVEL)
def set_volume(level: int, dry_run: bool = False) -> dict[str, Any]:
    """Set the laptop's volume.

    level: a whole number from 0 (silent) to 100 (loudest). Above 0 it also unmutes.
    The answer gives volume_before, so you can set it back if asked. dry_run: only show the change.
    """
    return _safely(desktop_logic.set_volume, level=level, dry_run=dry_run)


@mcp.tool(annotations=WRITE, meta=WRITE_LEVEL)
def media_control(action: str, dry_run: bool = False) -> dict[str, Any]:
    """Press a media key, like the keys on a keyboard: works for whatever app is playing (Spotify,
    YouTube in a browser, VLC...).

    action: "play_pause", "next", "previous" or "stop". dry_run: only say which key.
    """
    return _safely(desktop_logic.media_control, action=action, dry_run=dry_run)


@mcp.tool(annotations=WRITE, meta=WRITE_LEVEL)
def lock_screen(dry_run: bool = False) -> dict[str, Any]:
    """Lock the laptop, like Windows+L. Nothing is closed; the user's password opens it again.
    Only when the user asks for it. dry_run: only say it would lock.
    """
    return _safely(desktop_logic.lock_screen, dry_run=dry_run)


@mcp.tool(annotations=WRITE, meta=WRITE_LEVEL)
def show_in_explorer(path: str, dry_run: bool = False) -> dict[str, Any]:
    """Show the user a folder in File Explorer, or a file's folder with that file selected.
    Use it whenever the user wants to SEE a folder or a file ("open the folder", "show me where it is").
    It never opens or runs the file itself. Works anywhere Kairo can look, except blocked areas.

    path: the full path of a folder or file. dry_run: only say what would be shown.
    """
    return _safely(desktop_logic.show_in_explorer, path=path, dry_run=dry_run)


@mcp.tool(annotations=WRITE, meta=WRITE_LEVEL)
def open_file(path: str, dry_run: bool = False) -> dict[str, Any]:
    """Open a document, picture, song or video in its usual app, like double-clicking it.
    Only these kinds: PDF, Word/Excel/PowerPoint (.docx .xlsx .pptx), OpenDocument, text, Markdown, CSV,
    pictures, music and video. Programs, scripts, shortcuts, web pages and Office files that can hold
    macros are refused: use show_in_explorer for those, and the user opens them.

    path: the full path of the file. dry_run: only say what would open.
    """
    return _safely(desktop_logic.open_file, path=path, dry_run=dry_run)


if __name__ == "__main__":
    mcp.run("stdio")
