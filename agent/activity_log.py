"""Activity log: one line in logs/activity.jsonl for everything Kairo does.

Layer 3 (agent core, logger). The MCP servers write one line per tool call, and
the brain writes one line per question and answer. The dashboard only READS
this file (D-12). Rules: no secrets, no file contents, and writing the log can
never crash a tool. The logs folder is inside Kairo's protected zone (D-14),
so Kairo's own tools can never read, change or erase it.
Tests: L-01 to L-05 in TEST_CASES.md.
"""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from config import PROJECT_ROOT

DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "activity.jsonl"

# When the log is bigger than this, it is renamed to activity.old.jsonl and a new one starts.
MAX_LOG_BYTES = 5_000_000

# Long text (a long question, a long path) is cut, so one line stays small.
MAX_TEXT = 200

# A long list (like 100 paths to delete) keeps only its first items.
MAX_LIST = 10


def log_file() -> Path:
    """Where the log lives. Tests point KAIRO_LOG_FILE at a temporary file, never the real log."""
    return Path(os.environ.get("KAIRO_LOG_FILE", DEFAULT_LOG_FILE))


def log_event(event: str, **fields: Any) -> None:
    """Add one line to the log, like {"time": ..., "event": "tool", "tool": "search_files", ...}."""
    line = {"time": datetime.now().isoformat(timespec="seconds"), "event": event}
    line.update({key: _clean(value) for key, value in fields.items()})
    try:
        path = log_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        _rotate_if_big(path)
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(line, ensure_ascii=False) + "\n")  # one write = one whole line
    except OSError:
        pass  # a full disk or a locked file must never break a tool


def _clean(value: Any) -> Any:
    """Keep numbers, True/False and None. Cut long text and long lists. Clean every value inside."""
    if isinstance(value, dict):
        return {key: _clean(inner) for key, inner in value.items()}
    if isinstance(value, list):
        kept = [_clean(inner) for inner in value[:MAX_LIST]]
        return kept + ([f"... {len(value) - MAX_LIST} more"] if len(value) > MAX_LIST else [])
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = str(value)
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "..."


def _rotate_if_big(path: Path) -> None:
    """Start a new log when the current one is too big. Only the previous one is kept."""
    if path.exists() and path.stat().st_size > MAX_LOG_BYTES:
        path.replace(path.with_name("activity.old.jsonl"))
