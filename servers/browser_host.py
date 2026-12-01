"""Kairo's browser bridge: Chrome starts this program for the Kairo extension (Native Messaging, D-36).

Layer 2 (an adapter, not an MCP server). Chrome starts one bridge per Chrome profile that has the
Kairo extension, and talks to it through stdin and stdout: each message is 4 bytes of length, then
JSON (Chrome's Native Messaging format). No network port: Chrome only lets the extension with Kairo's
fixed ID start it (the allowed_origins in its registration, see browser_setup.py).
The bridge then waits on a private Windows named pipe for Kairo (browser_bridge.py, used by the
kairo-browser MCP server and by Kairo's window for approved cards). It answers only a caller that has
Kairo's key (in %LOCALAPPDATA%\\Kairo\\browser, which Kairo's tools never open) AND is one of Kairo's own
programs (KAIRO_SCRIPTS, KAIRO_MODULES, checked from the caller's process). So every action goes through
Kairo's rules, and no other program can drive my Chrome through the bridge. It also checks that Chrome
started it for the Kairo extension (the origin Chrome passes in).
It announces itself with one small file there (profile name, pipe, and the extension's version, so Kairo
can keep the extension in step with itself, D-42), removed when Chrome closes.
While the kill switch is on, it refuses every command (D-31).
Tests: BR-15, BR-17, BR-21 and BR-24 in TEST_CASES.md.
"""

import ctypes
import json
import os
import secrets
import struct
import sys
import threading
from datetime import datetime
from collections.abc import Callable
from ctypes import wintypes
from multiprocessing.connection import Listener
from pathlib import Path
from typing import Any, BinaryIO

import psutil

# Chrome starts this file directly, so Python only knows the servers/ folder. Add the kairo folder.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import journal, killswitch  # noqa: E402

HOST_NAME = "com.kairo.browser"
REPLY_SECONDS = 30
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# The only programs the bridge answers: Kairo's browser server (started by Kairo's brain), and Kairo's
# panel and terminal (they run the browser cards I approve). Each is Python running exactly this.
KAIRO_SCRIPTS = {PROJECT_ROOT / "servers" / "browser_server.py"}
KAIRO_MODULES = {"interfaces.desktop_app", "interfaces.terminal"}
MAX_TO_CHROME = 1024 * 1024  # Chrome refuses a bigger message from a bridge


class BridgeError(ValueError):
    """Something went wrong between Kairo and Chrome. The message is written for the model."""


def bridge_dir() -> Path:
    return journal.data_dir() / "browser"


def key_file() -> Path:
    return bridge_dir() / "bridge.key"


def auth_key() -> bytes:
    """Kairo's secret for the pipe, made once. Only Kairo's own programs can read it."""
    path = key_file()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(secrets.token_bytes(32))
    return path.read_bytes()


# ---------- Chrome's message format: 4 bytes of length, then JSON ----------


def read_message(stream: BinaryIO) -> dict[str, Any] | None:
    """The next message from Chrome, or None when Chrome closed the connection."""
    header = stream.read(4)
    if len(header) < 4:
        return None
    size = struct.unpack("<I", header)[0]
    message = json.loads(stream.read(size).decode("utf-8"))
    return message if isinstance(message, dict) else {}


def write_message(stream: BinaryIO, message: dict[str, Any]) -> None:
    data = json.dumps(message).encode("utf-8")
    if len(data) > MAX_TO_CHROME:
        raise BridgeError("The command is too big for Chrome.")
    stream.write(struct.pack("<I", len(data)) + data)
    stream.flush()


# ---------- One Chrome profile ----------


class Bridge:
    """Sends Kairo's commands to the extension and matches each reply to its command by number."""

    def __init__(self, to_chrome: BinaryIO) -> None:
        self.to_chrome = to_chrome
        self.profile = ""
        self.version = ""  # the extension's version, from its hello
        self._lock = threading.Lock()
        self._next_id = 0
        self._waiting: dict[int, threading.Event] = {}
        self._replies: dict[int, dict[str, Any]] = {}

    def ask_chrome(self, command: str, arguments: dict[str, Any], timeout: float = REPLY_SECONDS) -> dict[str, Any]:
        """One command to the extension, and its reply: {"ok": True, "result": ...} or {"ok": False, "error": ...}."""
        if killswitch.is_stopped():
            return {"ok": False, "error": killswitch.message()}
        with self._lock:
            self._next_id += 1
            number = self._next_id
            arrived = self._waiting[number] = threading.Event()
            write_message(self.to_chrome, {"type": "command", "id": number, "cmd": command, "args": arguments})
        if not arrived.wait(timeout):
            self._waiting.pop(number, None)
            return {"ok": False, "error": f"Chrome did not answer within {timeout:g} seconds."}
        return self._replies.pop(number)

    def on_message(self, message: dict[str, Any]) -> None:
        """A message from the extension: its hello (the profile's name and the extension's version), or a reply."""
        if message.get("type") == "hello":
            self.profile = str(message.get("profile") or "Chrome")[:60]
            self.version = str(message.get("version") or "")[:20]
        elif message.get("type") == "reply" and message.get("id") in self._waiting:
            self._replies[message["id"]] = message
            self._waiting.pop(message["id"]).set()


def serve(bridge: Bridge, listener: Listener, stopping: threading.Event,
          allowed: Callable[[int], bool] | None = None) -> None:
    """Accept Kairo's connections on the pipe until Chrome is gone. A caller without Kairo's key, one
    that is not one of Kairo's programs, or one that hangs up halfway is turned away; the bridge keeps
    listening. `allowed` checks the caller's process id (tests give their own)."""
    is_allowed = allowed or is_kairo_process
    while not stopping.is_set():
        try:
            connection = listener.accept()
        except Exception:  # noqa: BLE001 - a wrong key (AuthenticationError), a broken pipe, or closing
            continue
        if not is_allowed(client_process(connection)):
            connection.close()
            continue
        threading.Thread(target=_answer, args=(bridge, connection), daemon=True).start()


def client_process(connection: Any) -> int:
    """The process id of the program at the other end of the pipe, from Windows (0 if unknown)."""
    pid = wintypes.ULONG()
    handle = wintypes.HANDLE(connection.fileno())
    return pid.value if ctypes.windll.kernel32.GetNamedPipeClientProcessId(handle, ctypes.byref(pid)) else 0


def is_kairo_process(pid: int) -> bool:
    """True only for Kairo's own programs: Python running Kairo's browser server, panel or terminal."""
    try:
        process = psutil.Process(pid)
        return is_kairo_program(process.cmdline(), process.cwd())
    except (psutil.Error, OSError, ValueError):
        return False


def is_kairo_program(command_line: list[str], folder: str) -> bool:
    """Python running Kairo's browser server script, or `-m` one of Kairo's modules from the kairo folder."""
    if len(command_line) < 2 or Path(command_line[0]).name.lower() not in ("python.exe", "pythonw.exe"):
        return False
    first = command_line[1]
    if first == "-m":
        return len(command_line) > 2 and command_line[2] in KAIRO_MODULES and _same(Path(folder), PROJECT_ROOT)
    script = Path(first) if Path(first).is_absolute() else Path(folder) / first
    return any(_same(script, allowed) for allowed in KAIRO_SCRIPTS)


def _same(first: Path, second: Path) -> bool:
    try:
        return os.path.normcase(str(first.resolve())) == os.path.normcase(str(second.resolve()))
    except OSError:
        return False


def started_for_kairo(arguments: list[str], origins: list[str]) -> bool:
    """Chrome passes the calling extension's origin first (chrome-extension://<id>/). Only Kairo's."""
    return len(arguments) > 1 and arguments[1] in origins


def _answer(bridge: Bridge, connection: Any) -> None:
    with connection:
        while True:
            try:
                request = connection.recv()
            except (EOFError, OSError):
                return
            timeout = min(float(request.get("timeout") or REPLY_SECONDS), 120)
            connection.send(bridge.ask_chrome(str(request.get("cmd")), request.get("args") or {}, timeout))


# ---------- Announcing it to Kairo ----------


def register(pipe: str, profile: str, version: str = "") -> Path:
    """One small file per connected profile: Kairo reads these to find its Chrome profiles."""
    path = bridge_dir() / f"{os.getpid()}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"pid": os.getpid(), "pipe": pipe, "profile": profile, "version": version,
                                "since": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
    return path


def allowed_origins() -> list[str]:
    """The extension origins Kairo's setup registered with Chrome (browser_setup.py)."""
    try:
        manifest = json.loads((bridge_dir() / f"{HOST_NAME}.json").read_text(encoding="utf-8"))
        return [str(origin) for origin in manifest.get("allowed_origins", [])]
    except (OSError, ValueError):
        return []


def main() -> None:
    """Chrome runs this. It ends when Chrome closes the connection (the profile closed)."""
    if not started_for_kairo(sys.argv, allowed_origins()):
        sys.exit("Kairo's browser bridge only runs when Chrome starts it for the Kairo extension.")
    pipe = rf"\\.\pipe\kairo-browser-{os.getpid()}-{secrets.token_hex(6)}"
    listener = Listener(pipe, family="AF_PIPE", authkey=auth_key())
    bridge = Bridge(sys.stdout.buffer)
    announced: Path | None = None
    stopping = threading.Event()
    threading.Thread(target=serve, args=(bridge, listener, stopping), daemon=True).start()
    try:
        while (message := read_message(sys.stdin.buffer)) is not None:
            bridge.on_message(message)
            if message.get("type") == "hello":
                announced = register(pipe, bridge.profile, bridge.version)
    finally:
        stopping.set()
        if announced:
            announced.unlink(missing_ok=True)
        listener.close()


if __name__ == "__main__":
    main()
