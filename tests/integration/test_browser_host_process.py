"""Start the real bridge program the way Chrome does: browser_host.cmd, with the extension's origin (D-36).

Cases BR-17 and BR-24 with a real process: Chrome's message format through real stdin, the bridge
announcing the profile, cleaning up when Chrome closes, and refusing any other extension.
Uses a temporary Kairo data folder, so nothing touches my real setup.
"""

import json
import struct
import subprocess
import time
from pathlib import Path

from config import PROJECT_ROOT
from servers import browser_setup

LAUNCHER = PROJECT_ROOT / "servers" / "browser_host.cmd"


def start(data: Path, origin: str) -> subprocess.Popen:
    """Like Chrome: the launcher, the caller's origin, stdin and stdout as pipes."""
    folder = data / "browser"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "com.kairo.browser.json").write_text(json.dumps(browser_setup.host_manifest()), encoding="utf-8")
    environment = {**__import__("os").environ, "KAIRO_DATA_DIR": str(data)}
    return subprocess.Popen(["cmd", "/c", str(LAUNCHER), origin, "--parent-window=0"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment)


def wait_for(condition, seconds: float = 15) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.1)
    return False


def test_chrome_starts_the_bridge_and_it_announces_the_profile(temporary_data_dir: Path) -> None:
    """BR-17: hello in Chrome's format → a registration file; Chrome closes → the bridge ends and cleans up."""
    process = start(temporary_data_dir, f"chrome-extension://{browser_setup.extension_id()}/")
    hello = json.dumps({"type": "hello", "profile": "Personal", "version": "0.1.0"}).encode()
    process.stdin.write(struct.pack("<I", len(hello)) + hello)
    process.stdin.flush()
    announced = lambda: [json.loads(file.read_text()) for file in (temporary_data_dir / "browser").glob("[0-9]*.json")]
    assert wait_for(lambda: announced()), process.stderr.read().decode(errors="replace") if process.poll() else "no file"
    [info] = announced()
    assert info["profile"] == "Personal" and info["pipe"].startswith(r"\\.\pipe\kairo-browser-")
    process.stdin.close()  # Chrome closed the profile
    assert process.wait(timeout=15) == 0
    assert announced() == []


def test_another_extension_cannot_start_it(temporary_data_dir: Path) -> None:
    """BR-24: the origin is not Kairo's: the bridge exits at once and announces nothing."""
    process = start(temporary_data_dir, "chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/")
    _, error = process.communicate(timeout=15)
    assert process.returncode != 0 and b"only runs when Chrome starts it for the Kairo extension" in error
    assert list((temporary_data_dir / "browser").glob("[0-9]*.json")) == []
