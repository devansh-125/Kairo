"""Unit tests for servers/chrome_window.py and its hook in browser_bridge.send() (D-39). Case BR-31.

Never touches a real window: list_windows and raise_window are replaced (tests/conftest.py), and here by fakes.
"""

from pathlib import Path
from typing import Any

import psutil
import pytest

from servers import browser_bridge, chrome_window
from servers.browser_bridge import send as real_send  # before conftest replaces it

WINDOWS = [(11, "Inbox - Gmail - Google Chrome"), (22, "ishq song - YouTube - Google Chrome"),
           (33, "Kairo docs - Google Chrome")]


@pytest.mark.parametrize(("title", "handle"), [
    ("ishq song - YouTube", 22),   # the window showing that tab
    ("A tab in no window", 11),    # not found: the front window
    ("", 11),                      # no title (a page still loading): the front window
])
def test_pick_the_window_that_shows_the_tab(title: str, handle: int) -> None:
    """BR-31"""
    assert chrome_window.pick(WINDOWS, title) == handle


def test_pick_with_no_chrome_window() -> None:
    assert chrome_window.pick([], "ishq") is None


class FakeProcess:
    """A process with a name and a parent, like psutil.Process."""

    def __init__(self, pid: int, name: str, parent: "FakeProcess | None") -> None:
        self.pid, self._name, self._parent = pid, name, parent

    def name(self) -> str:
        return self._name

    def parent(self) -> "FakeProcess | None":
        return self._parent


def fake_processes(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """A chain from the first name (the top) down to the last (the bridge, pid 1)."""
    process = None
    for number, name in zip(range(len(names), 0, -1), names):
        process = FakeProcess(number, name, process)
    chain = {}
    while process:
        chain[process.pid] = process
        process = process.parent()
    monkeypatch.setattr(chrome_window.psutil, "Process", lambda pid: chain[pid])


def test_chrome_is_found_above_the_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-31: Chrome -> cmd.exe -> the venv's python.exe -> Python (the bridge)."""
    fake_processes(monkeypatch, "explorer.exe", "chrome.exe", "cmd.exe", "python.exe", "python.exe")
    assert chrome_window.chrome_process(1) == 4


def test_a_bridge_not_started_by_chrome_has_no_chrome(monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-31: started by hand, or by a test: no window is ever moved."""
    fake_processes(monkeypatch, "explorer.exe", "Code.exe", "python.exe")
    assert chrome_window.chrome_process(1) is None


def test_bring_to_front_raises_the_window_of_that_tab(monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-31"""
    raised: list[int] = []
    monkeypatch.setattr(chrome_window, "chrome_process", lambda pid: 500)
    monkeypatch.setattr(chrome_window, "list_windows", lambda pid: WINDOWS if pid == 500 else [])
    monkeypatch.setattr(chrome_window, "raise_window", lambda handle: raised.append(handle) or True)
    assert chrome_window.bring_to_front(1, "ishq song - YouTube") is True and raised == [22]


def test_a_window_problem_never_breaks_the_step(monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-31: the step already happened in Chrome; a closed process or a Windows error only means "not in front"."""
    def gone(pid: int) -> int:
        raise psutil.NoSuchProcess(pid)

    monkeypatch.setattr(chrome_window, "chrome_process", gone)
    assert chrome_window.bring_to_front(1, "x") is False


# ---------- The hook in browser_bridge.send() ----------


class FakeConnection:
    """Kairo's side of the named pipe, answering like the extension would."""

    def __init__(self, *arguments: Any, **options: Any) -> None:
        self.sent: dict = {}

    def __enter__(self) -> "FakeConnection":
        return self

    def __exit__(self, *details: Any) -> None:
        return None

    def send(self, message: dict) -> None:
        self.sent = message

    def poll(self, timeout: float) -> bool:
        return True

    def recv(self) -> dict:
        return {"ok": True, "result": {"tab": 7, "url": "https://www.youtube.com/", "title": "YouTube"}}


@pytest.fixture
def bridge(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[tuple[int, str]]:
    """The real send(), a fake pipe, and a record of every bring_to_front."""
    key = tmp_path / "bridge.key"
    key.write_bytes(b"k" * 32)
    raised: list[tuple[int, str]] = []
    monkeypatch.setattr(browser_bridge, "send", real_send)
    monkeypatch.setattr(browser_bridge, "profiles", lambda: [browser_bridge.Profile("Personal", 4242, "pipe",
                                                                                     browser_bridge.expected_version())])
    monkeypatch.setattr(browser_bridge, "key_file", lambda: key)
    monkeypatch.setattr(browser_bridge, "Client", FakeConnection)
    monkeypatch.setattr(chrome_window, "bring_to_front", lambda pid, title: raised.append((pid, title)) or True)
    return raised


@pytest.mark.parametrize("command", sorted(browser_bridge.SHOWN))
def test_every_step_i_should_see_comes_to_the_front(bridge: list, command: str) -> None:
    """BR-31: after the extension shows it, Windows is asked too, with the bridge's process and the tab's title."""
    browser_bridge.send("", command, {"tab": 7})
    assert bridge == [(4242, "YouTube")]


@pytest.mark.parametrize(("command", "arguments"), [
    ("describe", {"tab": 7, "ref": "e1"}), ("page", {"tab": 7}), ("tabs", {}), ("close", {"tab": 7}),
    ("switch_tab", {"to": "next", "dry_run": True}),
])
def test_looking_closing_and_dry_runs_move_no_window(bridge: list, command: str, arguments: dict) -> None:
    """BR-31"""
    browser_bridge.send("", command, arguments)
    assert bridge == []
