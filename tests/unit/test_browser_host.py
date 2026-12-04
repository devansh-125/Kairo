"""Unit tests for the browser bridge: servers/browser_host.py and servers/browser_bridge.py (D-36).

Cases BR-15 and BR-17. "Chrome" is a fake that answers through the bridge's own message format.
The last tests use a REAL Windows named pipe, with Kairo's key and with a wrong one.
"""

import io
import json
import os
import secrets
import struct
import threading
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener
from pathlib import Path

import pytest

from agent import killswitch
from servers import browser_bridge, browser_host
from servers.browser_bridge import BrowserError
from servers.browser_bridge import profiles as real_profiles
from servers.browser_bridge import send as real_send  # before conftest replaces it
from servers.browser_host import Bridge, read_message, write_message


def test_chromes_message_format_both_ways() -> None:
    """BR-17: 4 bytes of length (little-endian), then JSON."""
    stream = io.BytesIO()
    write_message(stream, {"type": "command", "id": 1, "cmd": "read"})
    data = stream.getvalue()
    assert struct.unpack("<I", data[:4])[0] == len(data) - 4
    assert read_message(io.BytesIO(data)) == {"type": "command", "id": 1, "cmd": "read"}
    assert read_message(io.BytesIO(b"")) is None  # Chrome closed the connection


class FakeExtension(io.RawIOBase):
    """Stands in for Chrome's side of stdout: reads each command and answers it, like background.js."""

    def __init__(self, answer: bool = True) -> None:
        self.bridge: Bridge | None = None
        self.commands: list[dict] = []
        self.answer = answer

    def writable(self) -> bool:
        return True

    def write(self, data: bytes) -> int:  # type: ignore[override]
        message = json.loads(bytes(data)[4:])
        self.commands.append(message)
        if self.answer and self.bridge:
            reply = {"type": "reply", "id": message["id"], "ok": True, "result": {"echo": message["cmd"]}}
            threading.Timer(0.01, self.bridge.on_message, args=(reply,)).start()
        return len(data)


def bridge_with(extension: FakeExtension) -> Bridge:
    bridge = Bridge(extension)  # type: ignore[arg-type]
    extension.bridge = bridge
    bridge.on_message({"type": "hello", "profile": "Personal", "version": browser_bridge.expected_version()})
    return bridge


def test_replies_are_matched_to_their_commands() -> None:
    """BR-17"""
    extension = FakeExtension()
    bridge = bridge_with(extension)
    assert bridge.profile == "Personal" and bridge.version == browser_bridge.expected_version()
    assert bridge.ask_chrome("read", {"tab": 1}) == {"type": "reply", "id": 1, "ok": True, "result": {"echo": "read"}}
    assert extension.commands[0] == {"type": "command", "id": 1, "cmd": "read", "args": {"tab": 1}}


def test_no_reply_is_a_clear_timeout() -> None:
    """BR-17"""
    bridge = bridge_with(FakeExtension(answer=False))
    reply = bridge.ask_chrome("read", {}, timeout=0.1)
    assert reply["ok"] is False and "did not answer within 0.1 seconds" in reply["error"]


def test_nothing_reaches_chrome_while_stopped() -> None:
    """BR-15"""
    extension = FakeExtension()
    killswitch.stop("hotkey")
    reply = bridge_with(extension).ask_chrome("click", {"tab": 1, "ref": "e1"})
    assert reply["ok"] is False and "stopped" in reply["error"].lower()
    assert extension.commands == []


def start_bridge(monkeypatch: pytest.MonkeyPatch, allowed=None):
    """A real bridge on a real named pipe, announced like Chrome's would be, with the real send().
    allowed=None means the real check: only Kairo's own programs."""
    monkeypatch.setattr(browser_bridge, "send", real_send)
    monkeypatch.setattr(browser_bridge, "profiles", real_profiles)
    pipe = rf"\\.\pipe\kairo-browser-test-{secrets.token_hex(6)}"
    listener = Listener(pipe, family="AF_PIPE", authkey=browser_host.auth_key())
    stopping = threading.Event()
    bridge = bridge_with(FakeExtension())
    threading.Thread(target=browser_host.serve, args=(bridge, listener, stopping, allowed), daemon=True).start()
    announced = browser_host.register(pipe, "Personal", bridge.version)

    def stop() -> None:
        stopping.set()
        announced.unlink(missing_ok=True)
        listener.close()
    return pipe, stop


@pytest.fixture
def real_bridge(monkeypatch: pytest.MonkeyPatch):
    """This test process stands in for Kairo's own program: Windows must report exactly its id."""
    pipe, stop = start_bridge(monkeypatch, allowed=lambda pid: pid == os.getpid())
    yield pipe
    stop()


def test_kairo_reaches_chrome_through_the_pipe(real_bridge: str) -> None:
    """BR-17: browser_bridge finds the profile by its file, connects with Kairo's key, gets the answer."""
    assert [profile.name for profile in browser_bridge.profiles()] == ["Personal"]
    assert browser_bridge.send("", "tabs", {}) == {"echo": "tabs", "profile": "Personal"}
    assert browser_bridge.send("personal", "read", {"tab": 1})["echo"] == "read"  # any letter case


def test_a_program_without_kairos_key_is_turned_away(real_bridge: str) -> None:
    """BR-17: a wrong key fails the handshake, and the bridge keeps serving Kairo afterwards."""
    with pytest.raises(AuthenticationError):
        Client(real_bridge, family="AF_PIPE", authkey=b"not kairo's key")
    assert browser_bridge.send("", "tabs", {})["echo"] == "tabs"


def test_a_closed_chrome_is_forgotten(real_bridge: str) -> None:
    """BR-01: a file left by a bridge that is gone is ignored and removed."""
    gone = browser_host.bridge_dir() / "999999.json"
    gone.write_text(json.dumps({"pid": 999999, "pipe": "x", "profile": "Old"}))
    assert [profile.name for profile in browser_bridge.profiles()] == ["Personal"]
    assert not gone.exists()
    with pytest.raises(BrowserError, match="No connected Chrome profile is called 'Old'"):
        browser_bridge.send("Old", "tabs", {})


# ---------- Only Kairo's own programs, only for Kairo's extension (D-36) ----------


def test_a_program_that_is_not_kairo_is_turned_away_even_with_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-21: pytest has Kairo's key, but it is not Kairo's browser server, panel or terminal."""
    _pipe, stop = start_bridge(monkeypatch)  # the real check, from the caller's process
    try:
        with pytest.raises(BrowserError, match="could not reach Chrome"):
            browser_bridge.send("", "tabs", {}, timeout=2)
    finally:
        stop()


KAIRO = str(browser_host.PROJECT_ROOT)
SERVER = str(browser_host.PROJECT_ROOT / "servers" / "browser_server.py")
PYTHON = r"C:\Program Files\Python312\python.exe"
PYTHONW = r"C:\Program Files\Python312\pythonw.exe"


@pytest.mark.parametrize("command_line, folder", [
    ([PYTHONW, SERVER, "--request", "q1"], r"C:\Temp\kairo-brain"),   # started by Kairo's brain
    ([PYTHONW, "-m", "interfaces.desktop_app"], KAIRO),               # the panel (it runs approved cards)
    ([PYTHON, "-m", "interfaces.terminal"], KAIRO),                   # the terminal
    ([PYTHON, "servers/browser_server.py"], KAIRO),                   # a relative path, from the kairo folder
])
def test_kairos_own_programs(command_line: list[str], folder: str) -> None:
    """BR-21"""
    assert browser_host.is_kairo_program(command_line, folder) is True


@pytest.mark.parametrize("command_line, folder", [
    ([PYTHON, r"C:\Users\Acer\Downloads\evil.py"], r"C:\Users\Acer"),
    ([PYTHON, "-c", "import servers.browser_bridge"], KAIRO),
    ([PYTHON, "-m", "interfaces.desktop_app"], r"C:\Users\Acer\Downloads"),  # a copy of Kairo elsewhere
    ([PYTHON, "-m", "pytest"], KAIRO),
    ([r"C:\Program Files\nodejs\node.exe", SERVER], KAIRO),
    ([PYTHON], KAIRO),
    ([], ""),
])
def test_anything_else_is_not_kairo(command_line: list[str], folder: str) -> None:
    """BR-21"""
    assert browser_host.is_kairo_program(command_line, folder) is False


def test_the_bridge_runs_only_for_kairos_extension() -> None:
    """BR-24: Chrome passes the calling extension's origin; another extension, or a start by hand, is refused."""
    kairo = ["chrome-extension://epfnmigfmfajcipmbkolgllkfbhpdodn/"]
    assert browser_host.started_for_kairo(["browser_host.py", kairo[0], "--parent-window=0"], kairo)
    assert not browser_host.started_for_kairo(["browser_host.py", "chrome-extension://someoneelse/"], kairo)
    assert not browser_host.started_for_kairo(["browser_host.py"], kairo)
    assert not browser_host.started_for_kairo(["browser_host.py", kairo[0]], [])  # setup never ran


# ---------- Chrome runs exactly Kairo's extension version (BR-39, D-42) ----------


@pytest.fixture
def pipe_calls(monkeypatch: pytest.MonkeyPatch) -> dict:
    """The real send() with a pretend pipe: records (pipe, command); "reload" makes the extension come back
    under a new bridge with the newer version, like Chrome does."""
    state: dict = {"asked": [], "registered": [browser_bridge.Profile("Personal", 1, "old-pipe", "0.5.0")],
                   "comes_back": True}

    def fake_ask(profile: browser_bridge.Profile, command: str, arguments: dict, timeout: float) -> dict:
        state["asked"].append((profile.pipe, command))
        if command == "reload" and state["comes_back"]:
            state["registered"] = [browser_bridge.Profile("Personal", 2, "new-pipe", "0.6.0")]
        return {"ok": True, "result": {"tabs": []}}

    monkeypatch.setattr(browser_bridge, "send", real_send)
    monkeypatch.setattr(browser_bridge, "profiles", lambda: list(state["registered"]))
    monkeypatch.setattr(browser_bridge, "_ask", fake_ask)
    monkeypatch.setattr(browser_bridge.time, "sleep", lambda seconds: None)
    return state


def test_the_same_version_just_runs(pipe_calls: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-39"""
    monkeypatch.setattr(browser_bridge, "expected_version", lambda: "0.5.0")
    browser_bridge.send("", "tabs", {})
    assert pipe_calls["asked"] == [("old-pipe", "tabs")]


def test_an_older_extension_that_can_update_itself_is_updated_first(pipe_calls: dict,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-39: Kairo asks it to reload, waits for the new bridge, and sends the command there."""
    monkeypatch.setattr(browser_bridge, "expected_version", lambda: "0.6.0")
    browser_bridge.send("", "tabs", {})
    assert pipe_calls["asked"] == [("old-pipe", "reload"), ("new-pipe", "tabs")]


def test_an_update_that_never_comes_back_says_what_to_do(pipe_calls: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-39"""
    monkeypatch.setattr(browser_bridge, "expected_version", lambda: "0.6.0")
    monkeypatch.setattr(browser_bridge, "UPDATE_SECONDS", 0.05)
    pipe_calls["comes_back"] = False
    with pytest.raises(BrowserError, match="did not come back.*Load the newest Kairo"):
        browser_bridge.send("", "tabs", {})
    assert pipe_calls["asked"] == [("old-pipe", "reload")]


@pytest.mark.parametrize("running", ["", "0.3.0", "0.4.0", "nonsense"])
def test_an_extension_too_old_to_update_itself_needs_me_once(pipe_calls: dict, running: str) -> None:
    """BR-39: today's bug. Nothing is sent to a mixed version; the AI is told exactly what I should click."""
    pipe_calls["registered"] = [browser_bridge.Profile("Personal", 1, "old-pipe", running)]
    with pytest.raises(BrowserError, match="older than Kairo.*Load the newest Kairo.*needed once"):
        browser_bridge.send("", "tabs", {})
    assert pipe_calls["asked"] == []


def test_the_registration_keeps_the_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-39: the bridge writes what the extension's hello said."""
    monkeypatch.setattr(browser_host, "bridge_dir", lambda: tmp_path)
    announced = browser_host.register("a-pipe", "Personal", "0.5.0")
    assert json.loads(announced.read_text(encoding="utf-8"))["version"] == "0.5.0"
