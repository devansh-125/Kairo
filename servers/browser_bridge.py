"""Kairo's side of the browser bridge: find my connected Chrome profiles and send one a command (D-36).

Layer 2 (adapter). Each Chrome profile with the Kairo extension has its own bridge program
(browser_host.py, started by Chrome) that announces itself with a small file. send() picks the
profile, connects to its private named pipe with Kairo's key, and returns the extension's answer.
Used by the kairo-browser MCP server, and by Kairo's window when I approve a browser card.
Before every command, Kairo checks that Chrome runs this folder's extension version, and updates it if it
can (D-42). After every command that I should SEE (open, read, click, type, show, media, switch_tab), Windows itself
is asked to bring that Chrome window to the front (chrome_window.py, D-39).
Tests never reach a real Chrome: tests/conftest.py replaces send() and profiles().
"""

import json
import time
from dataclasses import dataclass
from multiprocessing.connection import Client
from typing import Any

import psutil

from servers import chrome_window
from servers.browser_host import PROJECT_ROOT, REPLY_SECONDS, bridge_dir, key_file

# Chrome must run exactly the extension version in this folder (D-42). A mix of versions fails without saying
# why (DEVLOG 2026-11-30: an old background.js passed page.js's "needs a person" on as the video's state).
EXTENSION_MANIFEST = PROJECT_ROOT / "browser_extension" / "manifest.json"
FIRST_SELF_UPDATING = (0, 5, 0)  # from this version on, the extension reloads itself when Kairo asks
UPDATE_SECONDS = 15              # how long Kairo waits for the updated extension to connect again
OUTDATED = ("The Kairo extension in Chrome ({running}) is older than Kairo (version {expected}), so some things would "
            "fail without saying why. The user should click the Kairo icon in Chrome, press F5, then press “Load the "
            "newest Kairo”. This is needed once: from then on Kairo updates the extension by itself.")

# The extension shows these on screen; Windows is then asked to put that Chrome window in front.
SHOWN = {"open", "read", "click", "type", "show", "media", "switch_tab", "scroll"}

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
    version: str = ""  # the extension's version in this profile ("" from a bridge older than D-42)


def profiles() -> list[Profile]:
    """Every Chrome profile connected right now. A bridge that is gone (Chrome closed) is forgotten."""
    found = []
    for file in sorted(bridge_dir().glob("*.json")):
        try:
            info = json.loads(file.read_text(encoding="utf-8"))
            profile = Profile(str(info["profile"]), int(info["pid"]), str(info["pipe"]), str(info.get("version") or ""))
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
    profile = up_to_date(choose(profile_name))
    reply = _ask(profile, command, arguments, timeout)
    if not reply.get("ok"):
        raise BrowserError(str(reply.get("error") or "Chrome could not do it."))
    result = reply.get("result")
    answer = {**(result if isinstance(result, dict) else {}), "profile": profile.name}
    if command in SHOWN and not arguments.get("dry_run"):
        chrome_window.bring_to_front(profile.pid, str(answer.get("title") or ""))
    return answer


def expected_version() -> str:
    """The extension version in this folder: the one Chrome should run."""
    return str(json.loads(EXTENSION_MANIFEST.read_text(encoding="utf-8"))["version"])


def up_to_date(profile: Profile) -> Profile:
    """The profile, running this folder's extension version (D-42). One that can reload itself is asked to, and
    Kairo waits for it to connect again; an older one needs the user, once."""
    expected = expected_version()
    if _version(profile.version) >= _version(expected):
        return profile
    if _version(profile.version) < FIRST_SELF_UPDATING:
        running = f"version {profile.version}" if profile.version else "an older version"
        raise BrowserError(OUTDATED.format(running=running, expected=expected))
    _ask(profile, "reload", {}, REPLY_SECONDS)  # it answers first, then loads the newest files from this PC
    deadline = time.monotonic() + UPDATE_SECONDS
    while time.monotonic() < deadline:
        time.sleep(0.5)
        for fresh in profiles():
            if (fresh.name.casefold() == profile.name.casefold() and fresh.pid != profile.pid
                    and _version(fresh.version) >= _version(expected)):
                return fresh
    raise BrowserError(f"Kairo asked Chrome ({profile.name}) to load the newest Kairo extension, but it did not "
                       "come back. " + OUTDATED.format(running=f"version {profile.version}", expected=expected))


def _ask(profile: Profile, command: str, arguments: dict[str, Any], timeout: float) -> dict[str, Any]:
    """The pipe to that profile's bridge: one command, its reply."""
    try:
        with Client(profile.pipe, family="AF_PIPE", authkey=key_file().read_bytes()) as connection:
            connection.send({"cmd": command, "args": arguments, "timeout": timeout})
            if not connection.poll(timeout + 5):
                raise BrowserError(f"Chrome ({profile.name}) did not answer in time.")
            return connection.recv()
    except (OSError, EOFError) as error:
        raise BrowserError(f"Kairo could not reach Chrome ({profile.name}): {error}. Is that Chrome window still open?") from error


def _version(text: str) -> tuple[int, ...]:
    """ "0.5.0" -> (0, 5, 0). Unknown or odd: the oldest."""
    try:
        return tuple(int(part) for part in text.split("."))
    except ValueError:
        return (0,)


def _names(connected: list[Profile]) -> str:
    return ", ".join(f'"{profile.name}"' for profile in connected)
