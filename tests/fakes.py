"""Test helpers shared by several test files. Never touches the real Windows Recycle Bin.

The Windows Recycle Bin is FAKED with a folder: the fake moves the item there as $R...,
and writes a $I... file in exactly Windows' format (see agent/trash.py).
"""

import secrets
import shutil
import struct
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from agent import trash


def bin_info(original: Path, deleted_at: float, version: int = 2, size: int = 5) -> bytes:
    """A $I file exactly like Windows writes one."""
    filetime = int(deleted_at * 10_000_000) + trash.FILETIME_TO_UNIX
    if version == 2:
        path = (str(original) + "\0").encode("utf-16-le")
        return struct.pack("<qqqi", 2, size, filetime, len(path) // 2) + path
    return struct.pack("<qqq", 1, size, filetime) + str(original).encode("utf-16-le").ljust(520, b"\0")


def install_fake_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """A fixed drive with a 1,000 MB Recycle Bin, and a fake Recycle Bin folder.

    Change windows["type"] or windows["settings"] in a test to fake a USB stick, a full bin, ...
    """
    recycle_folder = tmp_path / "$Recycle.Bin" / "S-1-5-21-test"
    recycle_folder.mkdir(parents=True)
    windows = {"type": trash.DRIVE_FIXED, "settings": (1000, False), "bin": recycle_folder, "calls": []}

    def fake_send(paths: list[Path]) -> None:
        windows["calls"].append(len(paths))  # how many items each Windows call got
        for path in paths:
            code = secrets.token_hex(3).upper()
            shutil.move(str(path), str(recycle_folder / f"$R{code}{path.suffix}"))
            (recycle_folder / f"$I{code}{path.suffix}").write_bytes(bin_info(path, time.time()))

    monkeypatch.setattr(trash, "drive_type", lambda root: windows["type"])
    monkeypatch.setattr(trash, "bin_settings", lambda root: windows["settings"])
    monkeypatch.setattr(trash, "recycle_bin_folder", lambda drive: recycle_folder)
    monkeypatch.setattr(trash, "send_to_recycle_bin", fake_send)
    return windows


# ---------- A pretend Chrome profile with the Kairo extension (D-36) ----------


def link(ref: str, name: str, href: str) -> dict:
    return {"ref": ref, "kind": "link", "tag": "a", "name": name, "href": href}


def button(ref: str, name: str, **extra: object) -> dict:
    return {"ref": ref, "kind": "button", "tag": "button", "name": name, **extra}


def field(ref: str, **extra: object) -> dict:
    return {"ref": ref, "kind": "field", "tag": "input", "type": "text", **extra}


class FakeChrome:
    """One Chrome profile, as browser_bridge.send() would reach it. Pages are made with page(); a click on an
    element with "goes_to" (or Enter in a field with "on_enter") moves the tab there. A page made with media=
    has a video. Records every command, and which tab is in front (`shown`), like the real extension."""

    def __init__(self, name: str = "Personal") -> None:
        self.name = name
        self.pages: dict[str, dict] = {}
        self.redirects: dict[str, str] = {}
        self.tabs: dict[int, str] = {}
        self.calls: list[tuple[str, dict]] = []
        self.goes_to: dict[str, str] = {}
        self.shown: int | None = None
        self.scrolled: list[tuple[int, str]] = []
        self.own_tabs: dict[int, dict] = {}  # my own tabs, outside the Kairo group: {tab: {"url", "title"}}

    def own_tab(self, url: str, title: str) -> int:
        """One of my own tabs (Gmail, WhatsApp...), to the left of Kairo's tabs. Kairo may only switch to it."""
        tab = 100 + len(self.own_tabs)
        self.own_tabs[tab] = {"url": url, "title": title}
        return tab

    def switch_tab(self, to: str, dry_run: bool) -> dict:
        """What background.js's switch_tab does, on the pretend window: my tabs, then Kairo's."""
        from servers.browser_bridge import BrowserError
        row = [(tab, info["url"], info["title"]) for tab, info in self.own_tabs.items()]
        row += [(tab, url, self.pages.get(url, {}).get("title", "")) for tab, url in self.tabs.items()]
        here = next((place for place, (tab, _, _) in enumerate(row) if tab == self.shown), 0)
        wanted = to.lower()
        places = {"next": (here + 1) % len(row), "previous": (here - 1) % len(row), "first": 0, "last": len(row) - 1}
        if wanted in places:
            place = places[wanted]
        elif wanted.isdigit():
            place = int(wanted) - 1
            if not 0 <= place < len(row):
                raise BrowserError(f"This Chrome window has {len(row)} tabs, so there is no tab {wanted}.")
        else:
            matches = [place for place, (_, url, title) in enumerate(row)
                       if all(word in f"{title} {url}".lower() for word in wanted.split())]
            if not matches:
                raise BrowserError(f"No open tab has “{to}” in its name or address.")
            place = matches[0]
        tab, url, title = row[place]
        if not dry_run:
            self.shown = tab
        return {"tab": tab, "site": urlsplit(url).hostname or "", "title": title, "position": place + 1, "of": len(row),
                "kairo_tab": tab in self.tabs, "profile": self.name}

    def install(self, monkeypatch: pytest.MonkeyPatch) -> "FakeChrome":
        from servers import browser_bridge
        monkeypatch.setattr(browser_bridge, "send", self.send)
        monkeypatch.setattr(browser_bridge, "profiles", lambda: [browser_bridge.Profile(self.name, 1, "fake-pipe")])
        return self

    def page(self, url: str, title: str = "A page", text: str = "", elements: list[dict] | None = None,
             signals: dict | None = None, media: dict | None = None) -> None:
        self.pages[url] = {"title": title, "text": text, "elements": elements or [], "signals": signals or {},
                           "media": media}

    def play_media(self, tab: int, action: str, seconds: int, speed: float = 1.0) -> dict:
        """What page.js does to the page's video, on a pretend one: {"time", "duration", "playing", "muted", "blocked"}.
        "no_person": Chrome wants a person and the user has not allowed "Act as a person" (D-41)."""
        from servers.browser_bridge import BrowserError
        media = self.pages.get(self.tabs[tab], {}).get("media")
        if media is None:
            raise BrowserError("There is no video or song on this page. Open the video's page first.")
        if action in ("play", "restart", "fullscreen", "picture_in_picture") and media.get("no_person"):
            raise BrowserError("Chrome lets only a person turn on full screen. Kairo can do this itself once the user "
                               "presses “Allow” under “3. Let Kairo act as a person” on the Kairo extension's options page.")
        if action == "restart":
            media["time"] = 0
        changes = {"play": {"playing": True}, "restart": {"playing": True}, "pause": {"playing": False},
                   "forward": {"time": min(media["duration"], media["time"] + seconds)},
                   "back": {"time": max(0, media["time"] - seconds)}, "mute": {"muted": True}, "unmute": {"muted": False},
                   "speed": {"speed": speed}, "fullscreen": {"fullscreen": True}, "exit_fullscreen": {"fullscreen": False},
                   "picture_in_picture": {"picture_in_picture": True},
                   "exit_picture_in_picture": {"picture_in_picture": False}}
        media.update(changes[action])
        return {"playing": media.get("playing", False), "muted": media.get("muted", False), "time": media["time"],
                "duration": media["duration"], "speed": media.get("speed", 1), "fullscreen": media.get("fullscreen", False),
                "picture_in_picture": media.get("picture_in_picture", False), "profile": self.name}

    def find(self, tab: int, ref: str) -> dict:
        from servers.browser_bridge import BrowserError
        for element in self.pages.get(self.tabs[tab], {}).get("elements", []):
            if element["ref"] == ref:
                return {key: value for key, value in element.items() if key not in ("goes_to", "on_enter")}
        raise BrowserError("That element is not on the page any more. Read the page again.")

    def send(self, profile: str, command: str, arguments: dict, timeout: float = 30) -> dict:
        from servers.browser_bridge import BrowserError
        if profile and profile.casefold() != self.name.casefold():
            raise BrowserError(f"No connected Chrome profile is called {profile!r}.")
        self.calls.append((command, arguments))
        tab = arguments.get("tab")
        if command == "open":
            tab = len(self.tabs) + 1
            self.tabs[tab] = self.redirects.get(arguments["url"], arguments["url"])
        elif command in ("read", "describe", "click", "type", "page", "close", "show", "media", "scroll") and tab not in self.tabs:
            raise BrowserError("Kairo only works in tabs of its purple “Kairo” group, and this tab is not in it.")
        if command in ("open", "read", "click", "type", "show", "media", "scroll"):
            self.shown = tab  # the real extension brings the tab it works in to the front
        if command == "close":
            del self.tabs[tab]
            return {"closed": tab, "profile": self.name}
        if command == "tabs":
            return {"tabs": [{"tab": number, "url": url, "active": number == self.shown}
                             for number, url in self.tabs.items()], "profile": self.name}
        if command == "media":
            return self.play_media(tab, arguments["action"], arguments["seconds"], arguments.get("speed", 1.0))
        if command == "scroll":
            ref = arguments.get("ref") or ""
            self.scrolled.append((tab, arguments["direction"], ref) if ref else (tab, arguments["direction"]))
            return {"at_top": arguments["direction"] == "top", "at_bottom": arguments["direction"] == "bottom",
                    "area": "Chat list" if ref else "the page", "moved": 2200 if arguments["direction"] == "bottom" else 800,
                    "profile": self.name}
        if command == "switch_tab":
            return self.switch_tab(arguments["to"], bool(arguments.get("dry_run")))
        if command == "describe":
            return {"element": self.find(tab, arguments["ref"]), "url": self.tabs[tab], "profile": self.name}
        if command in ("click", "type"):
            element = self.find(tab, arguments["ref"])
            if arguments.get("expect") != element:
                raise BrowserError("The page changed since Kairo looked at it. Read the page again.")
            raw = next(item for item in self.pages[self.tabs[tab]]["elements"] if item["ref"] == arguments["ref"])
            target = raw.get("goes_to") if command == "click" else (raw.get("on_enter") if arguments.get("enter") else None)
            if target:
                self.tabs[tab] = target
        url = self.tabs[tab]
        shown = self.pages.get(url, {"title": "", "text": "", "elements": [], "signals": {}})
        answer = {"tab": tab, "url": url, "title": shown["title"], "profile": self.name}
        if command == "read":
            answer.update(text=shown["text"], more_text=False, signals=shown["signals"],
                          elements=[{key: value for key, value in element.items() if key not in ("goes_to", "on_enter")}
                                    for element in shown["elements"]])
        return answer

    def did(self, command: str) -> list[dict]:
        """The arguments of every call of one command."""
        return [arguments for name, arguments in self.calls if name == command]
