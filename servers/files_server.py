"""files_server: Kairo's MCP server for files.

Layer 2 (MCP server). Thin wrappers only: each tool calls one plain function in
files_logic.py and turns expected errors into a ToolError, so the model reads a
clear message instead of a crash. Talks over stdio only, never a network port.

Try it by hand:   uv run mcp dev servers/files_server.py
Used by Claude Code through .mcp.json in the kairo folder.
"""

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

# MCP starts this file directly, so Python only knows the servers/ folder.
# Add the kairo folder, so "import config" and "from servers import ..." work.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp_types import ToolAnnotations  # noqa: E402

from servers import files_logic  # noqa: E402

mcp = MCPServer(
    name="kairo-files",
    instructions=(
        "Kairo's file tools. They can look anywhere on the C: and D: drives, except blocked "
        "areas (secrets, Windows system folders, other users, Kairo itself). "
        rf'Use full paths like "{Path.home()}\Downloads". A relative path like "a.txt" means the sandbox.'
    ),
)

# READ tools only look. These hints tell the client (like Claude Code) that they change nothing.
READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
READ_LEVEL = {"kairo_level": "READ"}


def _safely(function: Callable[..., dict[str, Any]], *args: Any) -> dict[str, Any]:
    """Run one logic function. Turn expected errors into a ToolError with a clear message."""
    try:
        return function(*args)
    except (ValueError, OSError) as error:  # PathNotAllowedError and FileToolError are ValueErrors
        raise ToolError(str(error)) from error


@mcp.tool(annotations=READ, meta=READ_LEVEL)
def list_folder(folder: str = ".") -> dict[str, Any]:
    """List the files and folders directly inside one folder (not its subfolders).

    folder: a full path like "C:\\Users\\Acer\\Desktop" or "D:\\", or "." for the sandbox.
    Blocked items (secrets, system files) are hidden. Shows at most 200 items;
    "truncated" says if there were more.
    """
    return _safely(files_logic.list_folder, folder)


@mcp.tool(annotations=READ, meta=READ_LEVEL)
def file_info(path: str) -> dict[str, Any]:
    """Get the type, size in bytes, extension, created date and modified date of one file or folder.

    path: a full path like "C:\\Users\\Acer\\Downloads\\a.pdf", or a path relative to the sandbox.
    """
    return _safely(files_logic.file_info, path)


@mcp.tool(annotations=READ, meta=READ_LEVEL)
def search_files(
    name_contains: str = "",
    extension: str = "",
    modified_within_days: int | None = None,
    folder: str = ".",
    limit: int = 50,
) -> dict[str, Any]:
    """Find files in a folder and all its subfolders. Every filter you give must match.

    name_contains: part of the file name, any letter case (e.g. "invoice").
    extension: file type like "pdf" or ".jpg". Empty means any type.
    modified_within_days: only files changed in the last N days. Empty means any date.
    folder: where to start, like "C:\\Users\\Acer\\Documents"; "." is the sandbox.
      Start from the most likely folder (Downloads, Documents, Desktop): a whole drive is slow.
    limit: 1 to 200 file details to return.
    "total_found" is the EXACT number of ALL matching files, even beyond the limit,
    so use it to answer "how many" questions. Never page through results to count.
    A search stops after 20 seconds; then "stopped_early" is true and total_found is only a minimum.
    Blocked areas and program folders like node_modules are skipped.
    """
    return _safely(
        files_logic.search_files, name_contains, extension, modified_within_days, folder, limit
    )


if __name__ == "__main__":
    mcp.run("stdio")
