"""Kairo's side of the browser bridge: find my connected Chrome profiles and send one a command (D-36).

Layer 2 (adapter). Each Chrome profile with the Kairo extension has its own bridge program
(browser_host.py, started by Chrome) that announces itself with a small file. send() picks the
profile, connects to its private named pipe with Kairo's key, and returns the extension's answer.
Used by the kairo-browser MCP server, and by Kairo's window when I approve a browser card.
After every command that I should SEE (open, read, click, type, show, media, switch_tab), Windows itself
is asked to bring that Chrome window to the front (chrome_window.py, D-39).
Tests never reach a real Chrome: tests/conftest.py replaces send() and profiles().
"""

import json
from dataclasses import dataclass
from multiprocessing.connection import Client
from typing import Any

import psutil

from servers import chrome_window
from servers.browser_host import REPLY_SECONDS, bridge_dir, key_file

# The extension shows these on screen; Windows is then asked to put that Chrome window in front.
SHOWN = {"open", "read", "click", "type", "show", "media", "switch_tab"}

NO_PROFILE = ("No Chrome profile with the Kairo extension is connected. The user should open Chrome in a profile "
              "that has the Kairo extension (setup: uv run python -m servers.browser_setup, then load the "
              "browser_extension folder in chrome://extensions).")


class BrowserError(ValueError):
    """Chrome could not do it, or is not there. The message is written for the model."""


@dataclass(frozen=True)
class Profile:
    """One connected Chrome profile: the name I gave it in the extension, and its bridge's pipe."""

    name: str
    pid: int
    pipe: str


def profiles() -> list[Profile]:
    """Every Chrome profile connected right now. A bridge that is gone (Chrome closed) is forgotten."""
    found = []
    for file in sorted(bridge_dir().glob("*.json")):
        try:
            info = json.loads(file.read_text(encoding="utf-8"))
            profile = Profile(str(info["profile"]), int(info["pid"]), str(info["pipe"]))
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if psutil.pid_exists(profile.pid):
            found.append(profile)
        else:
            file.unlink(missing_ok=True)
    return found


def choose(name: str = "") -> Profile:
    """The profile to use: the one named, or the only one connected."""
    connected = profiles()
    if not connected:
        raise BrowserError(NO_PROFILE)
    if name.strip():
        for profile in connected:
            if profile.name.casefold() == name.strip().casefold():
                return profile
        raise BrowserError(f"No connected Chrome profile is called {name!r}. Connected: {_names(connected)}.")
    if len(connected) == 1:
        return connected[0]
    raise BrowserError(f"Several Chrome profiles are connected: {_names(connected)}. Say which one with profile=...")


def send(profile_name: str, command: str, arguments: dict[str, Any], timeout: float = REPLY_SECONDS) -> dict[str, Any]:
    """One command to the extension in that profile. Returns its result, with "profile" added."""
    profile = choose(profile_name)
    try:
        with Client(profile.pipe, family="AF_PIPE", authkey=key_file().read_bytes()) as connection:
            connection.send({"cmd": command, "args": arguments, "timeout": timeout})
            if not connection.poll(timeout + 5):
                raise BrowserError(f"Chrome ({profile.name}) did not answer in time.")
            reply = connection.recv()
    except (OSError, EOFError) as error:
        raise BrowserError(f"Kairo could not reach Chrome ({profile.name}): {error}. Is that Chrome window still open?") from error
    if not reply.get("ok"):
        raise BrowserError(str(reply.get("error") or "Chrome could not do it."))
    result = reply.get("result")
    answer = {**(result if isinstance(result, dict) else {}), "profile": profile.name}
    if command in SHOWN and not arguments.get("dry_run"):
        chrome_window.bring_to_front(profile.pid, str(answer.get("title") or ""))
    return answer


def _names(connected: list[Profile]) -> str:
    return ", ".join(f'"{profile.name}"' for profile in connected)
