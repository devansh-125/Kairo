"""Unit tests for servers/desktop_logic.py (D-33, D-34). Cases DK-01 to DK-23 in docs/TEST_CASES.md.

The parts that touch Windows are replaced by fakes that only record what would have happened:
no app opens, my volume does not change, no key is pressed, the laptop is not locked, and no real
window is listed or brought forward.
"""

import os
import sys
from pathlib import Path

import pytest

from servers import app_windows, chrome_window, desktop_logic
from servers import screen as screen_adapter
from servers.desktop_logic import DesktopToolError
from servers.path_safety import PathNotAllowedError

APPS = {"VS Code": "Microsoft.VisualStudioCode", "Notepad": "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"}


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch) -> dict:
    """A fake Windows: records started apps, pressed keys and locks; speakers at 45, not muted."""
    fake: dict = {"started": [], "keys": [], "locked": 0, "volume": 45, "muted": True}
    monkeypatch.setattr(desktop_logic, "start_app", fake["started"].append)
    monkeypatch.setattr(desktop_logic, "press_key", fake["keys"].append)
    monkeypatch.setattr(desktop_logic, "lock_workstation", lambda: fake.update(locked=fake["locked"] + 1))
    monkeypatch.setattr(desktop_logic, "read_volume", lambda: (fake["volume"], fake["muted"]))

    def write_volume(level: int, unmute: bool = False) -> None:
        fake["volume"] = level
        fake["muted"] = fake["muted"] and not unmute

    monkeypatch.setattr(desktop_logic, "write_volume", write_volume)
    return fake


@pytest.mark.parametrize("name", ["VS Code", "vs code", "  VS CODE "])
def test_open_an_app_from_the_list(windows: dict, name: str) -> None:
    """DK-01: any letter case; Windows gets the app ID from the list, never a path."""
    assert desktop_logic.open_app(name, apps=APPS) == {"dry_run": False, "opened": "VS Code"}
    assert windows["started"] == ["Microsoft.VisualStudioCode"]


@pytest.mark.parametrize("name", ["cmd", "powershell", r"C:\x.exe", "notepad & calc", "Microsoft.VisualStudioCode", ""])
def test_anything_not_on_the_list_is_refused(windows: dict, name: str) -> None:
    """DK-02: nothing starts, and the error lists what CAN be opened."""
    with pytest.raises(DesktopToolError, match="not on Kairo's list of apps. It can open: VS Code, Notepad"):
        desktop_logic.open_app(name, apps=APPS)
    assert windows["started"] == []


def test_open_app_dry_run(windows: dict) -> None:
    """DK-03"""
    assert desktop_logic.open_app("notepad", dry_run=True, apps=APPS) == {"dry_run": True, "would_open": "Notepad"}
    assert windows["started"] == []


def test_the_real_list_has_my_apps() -> None:
    """The list in config.py: every group I chose, and only Windows app IDs (no paths to .exe files)."""
    names = desktop_logic.app_names()
    for name in ("VS Code", "Chrome", "Word", "WhatsApp", "VLC", "Notepad", "Task Manager"):
        assert name in names
    assert len(names) == len({name.casefold() for name in names})  # no two names differ only in case


def test_set_volume_says_before_and_after_and_unmutes(windows: dict) -> None:
    """DK-04"""
    assert desktop_logic.set_volume(30) == {"dry_run": False, "volume_before": 45, "volume_after": 30, "muted": False}


def test_volume_dry_run_and_zero(windows: dict) -> None:
    """DK-04: a dry run changes nothing; 0 is silent but does not unmute."""
    assert desktop_logic.set_volume(80, dry_run=True)["volume_after"] == 80
    assert windows["volume"] == 45
    assert desktop_logic.set_volume(0)["muted"] is True


@pytest.mark.parametrize("level", [-1, 101, 50.5, True, "30"])
def test_bad_volume(windows: dict, level: object) -> None:
    """DK-05"""
    with pytest.raises(DesktopToolError, match="whole number from 0 to 100"):
        desktop_logic.set_volume(level)  # type: ignore[arg-type]
    assert windows["volume"] == 45


@pytest.mark.parametrize(("action", "code"), [("play_pause", 0xB3), ("next", 0xB0), ("previous", 0xB1), ("stop", 0xB2)])
def test_media_keys(windows: dict, action: str, code: int) -> None:
    """DK-06"""
    assert desktop_logic.media_control(action)["dry_run"] is False
    assert windows["keys"] == [code]


def test_unknown_media_action(windows: dict) -> None:
    with pytest.raises(DesktopToolError, match="Unknown media action 'rewind'"):
        desktop_logic.media_control("rewind")
    assert windows["keys"] == []


def test_lock_screen(windows: dict) -> None:
    """DK-07: a dry run does nothing."""
    assert desktop_logic.lock_screen(dry_run=True) == {"dry_run": True, "would_lock": True}
    assert windows["locked"] == 0
    assert desktop_logic.lock_screen() == {"dry_run": False, "locked": True}
    assert windows["locked"] == 1


def test_reading_the_real_volume_works() -> None:
    """Only READS my real speakers (never changes them): proves the Windows audio part works.
    A computer with no speakers at all (like GitHub's, D-49) has nothing to read, so there it skips."""
    try:
        level, muted = desktop_logic.read_volume()
    except DesktopToolError as error:
        if str(error) != desktop_logic.NO_SPEAKERS:
            raise  # any other problem is a real failure
        pytest.skip("this computer has no speakers or headphones")
    assert 0 <= level <= 100 and isinstance(muted, bool)


def fake_speakers_error(monkeypatch: pytest.MonkeyPatch, hresult: int, text: str) -> None:
    """Make Windows' audio answer with an error, as it does on a computer without a sound card."""
    from _ctypes import COMError

    from pycaw.pycaw import AudioUtilities

    def get_speakers() -> None:
        raise COMError(hresult, text, (None, None, None, 0, None))

    monkeypatch.setattr(AudioUtilities, "GetSpeakers", staticmethod(get_speakers))


def test_no_audio_device_gives_a_clear_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """DK-37: Windows says "Element not found"; Kairo says what that means. Found by the first GitHub run."""
    fake_speakers_error(monkeypatch, desktop_logic.NO_AUDIO_DEVICE, "Element not found.")
    with pytest.raises(DesktopToolError, match=r"^No speakers or headphones were found\.$"):
        desktop_logic.read_volume()
    with pytest.raises(DesktopToolError, match=r"^No speakers or headphones were found\.$"):
        desktop_logic.set_volume(30)


def test_other_audio_errors_are_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """DK-37: any other audio error still becomes a clear tool error, never a raw COMError."""
    fake_speakers_error(monkeypatch, -2147024891, "Access is denied.")  # 0x80070005
    with pytest.raises(DesktopToolError, match="Windows could not reach the speakers' volume: .*Access is denied"):
        desktop_logic.read_volume()


# ---------- show_in_explorer and open_file (D-34) ----------


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> dict:
    """A fake File Explorer and a fake double-click: they only record what would have opened."""
    fake: dict = {"explorer": [], "files": []}
    monkeypatch.setattr(desktop_logic, "launch_explorer", fake["explorer"].append)
    monkeypatch.setattr(desktop_logic, "start_file", fake["files"].append)
    return fake


@pytest.fixture
def home(tmp_path):
    """A pretend allowed root with a folder, a PDF and a program."""
    (tmp_path / "Downloads" / "Resume").mkdir(parents=True)
    (tmp_path / "Downloads" / "Resume" / "cv.pdf").write_text("pdf")
    (tmp_path / "Downloads" / "setup.exe").write_text("exe")
    return tmp_path


def test_show_a_folder_opens_explorer_at_it(opened: dict, home) -> None:
    """DK-10: the exact folder, quoted, so a name with spaces or commas stays one path."""
    folder = home / "Downloads" / "Resume"
    result = desktop_logic.show_in_explorer(str(folder), allowed_roots=[home])
    assert result == {"dry_run": False, "shown": {"folder": str(folder)}}
    assert opened["explorer"] == [f'"{folder}"'] and opened["files"] == []


def test_show_a_file_selects_it_and_never_opens_it(opened: dict, home) -> None:
    """DK-11: a program can be SHOWN (selected in its folder), never run."""
    program = home / "Downloads" / "setup.exe"
    result = desktop_logic.show_in_explorer(str(program), allowed_roots=[home])
    assert result["shown"] == {"folder": str(program.parent), "selected": "setup.exe"}
    assert opened["explorer"] == [f'/select,"{program}"'] and opened["files"] == []


@pytest.mark.parametrize("name", ["cv.pdf", "Notes.DOCX", "photo.JPG", "song.mp3", "clip.mp4", "list.csv", "plan.md"])
def test_open_a_safe_file_in_its_usual_app(opened: dict, home, name: str) -> None:
    """DK-12: documents, pictures, music and video open, in any letter case."""
    file = home / name
    file.write_text("x")
    assert desktop_logic.open_file(str(file), allowed_roots=[home]) == {"dry_run": False, "opened": str(file)}
    assert opened["files"] == [file]


@pytest.mark.parametrize("name", ["setup.exe", "run.bat", "run.cmd", "script.ps1", "install.msi", "app.lnk",
                                  "site.url", "page.html", "page.htm", "logo.svg", "old.doc", "macro.docm",
                                  "sheet.xls", "sheet.xlsm", "cv.pdf.exe", "a.vbs", "a.js", "a.jar", "a.reg",
                                  "a.scr", "a.hta", "a.py", "README"])
def test_programs_scripts_and_macro_files_are_never_opened(opened: dict, home, name: str) -> None:
    """DK-13: an allow list, so anything that can run code (or anything odd) is refused."""
    file = home / name
    file.write_text("x")
    with pytest.raises(DesktopToolError, match="Use show_in_explorer"):
        desktop_logic.open_file(str(file), allowed_roots=[home])
    assert opened["files"] == []


def test_a_name_ending_in_a_dot_is_never_opened(opened: dict, home) -> None:
    """DK-13: Windows drops a final dot, so "a.exe." means a.exe: still a program, still refused.
    Since D-52 the path gate itself refuses it, before the allow list is even asked."""
    (home / "a.exe").write_text("x")
    with pytest.raises(PathNotAllowedError, match="ends with a dot or a space"):
        desktop_logic.open_file(str(home / "a.exe."), allowed_roots=[home])
    assert opened["files"] == []


@pytest.mark.parametrize("make, path, message", [
    (lambda home: (home / ".ssh").mkdir(), ".ssh", "secrets"),
    (lambda home: (home / "keys.pem").write_text("k"), "keys.pem", "secrets"),
    (lambda home: None, r"C:\Windows\System32\notepad.exe", "Windows system folder"),
    (lambda home: None, "missing.pdf", "Not found"),
    (lambda home: (home / "cv.pdf").write_text("x"), "cv.pdf:hidden", "only allowed after a drive letter"),
])
def test_the_same_gate_as_read_tools(opened: dict, home, make, path: str, message: str) -> None:
    """DK-14: blocked areas, data streams and missing files are refused by both tools."""
    make(home)
    target = path if ":" in path[:2] else str(home / path)
    for tool in (desktop_logic.show_in_explorer, desktop_logic.open_file):
        with pytest.raises(ValueError, match=message):
            tool(target, allowed_roots=[home])
    assert opened == {"explorer": [], "files": []}


def test_kairo_itself_is_never_shown_or_opened(opened: dict) -> None:
    """DK-14 (D-14): not even its own config.py in an editor."""
    from config import PROJECT_ROOT
    for tool in (desktop_logic.show_in_explorer, desktop_logic.open_file):
        with pytest.raises(ValueError, match="part of Kairo itself"):
            tool(str(PROJECT_ROOT / "config.py"), allowed_roots=[PROJECT_ROOT.parent])
    assert opened == {"explorer": [], "files": []}


def test_outside_the_allowed_roots_or_a_link_is_refused(opened: dict, home, tmp_path_factory) -> None:
    """DK-14: outside the roots; a junction (it would open the folder it points to)."""
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    with pytest.raises(ValueError, match="outside the allowed folders"):
        desktop_logic.show_in_explorer(str(elsewhere), allowed_roots=[home])
    import _winapi
    _winapi.CreateJunction(str(home / "Downloads"), str(home / "link"))
    with pytest.raises(DesktopToolError, match="is a link"):
        desktop_logic.show_in_explorer(str(home / "link"), allowed_roots=[home])
    assert opened == {"explorer": [], "files": []}


def test_open_file_on_a_folder_says_to_show_it(opened: dict, home) -> None:
    """DK-14"""
    with pytest.raises(DesktopToolError, match="is a folder. Use show_in_explorer"):
        desktop_logic.open_file(str(home / "Downloads"), allowed_roots=[home])


def test_dry_run_opens_nothing(opened: dict, home) -> None:
    """DK-15"""
    pdf = home / "Downloads" / "Resume" / "cv.pdf"
    assert desktop_logic.open_file(str(pdf), dry_run=True, allowed_roots=[home]) == {
        "dry_run": True, "would_open": str(pdf)}
    assert desktop_logic.show_in_explorer(str(pdf), dry_run=True, allowed_roots=[home])["would_show"] == {
        "folder": str(pdf.parent), "selected": "cv.pdf"}
    assert opened == {"explorer": [], "files": []}


# ---------- My windows (D-46) ----------

WINDOWS = [  # front to back, like Windows lists them
    app_windows.AppWindow(101, "Visual Studio Code", "notes.md - college - Visual Studio Code", False),
    app_windows.AppWindow(102, "Google Chrome", "Kesariya - YouTube - Google Chrome", False),
    app_windows.AppWindow(103, "Visual Studio Code", "brain.py - kairo - Visual Studio Code", False),
    app_windows.AppWindow(104, "Google Chrome", "Inbox - Gmail - Google Chrome", False),
    app_windows.AppWindow(105, "Visual Studio Code", "Claude Code - kairo - Visual Studio Code", True),
    app_windows.AppWindow(106, "Windows Explorer", "Downloads", True),
]


@pytest.fixture
def screen(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Fake windows on a fake screen: records which window was brought to the front."""
    fake: dict = {"windows": list(WINDOWS), "raised": [], "windows_says_yes": True}
    monkeypatch.setattr(app_windows, "open_windows", lambda: fake["windows"])

    def raise_window(handle: int) -> bool:
        fake["raised"].append(handle)
        return fake["windows_says_yes"]

    monkeypatch.setattr(chrome_window, "raise_window", raise_window)
    return fake


def test_list_my_windows_front_to_back(screen: dict) -> None:
    """DK-17"""
    result = desktop_logic.list_windows()
    assert result["count"] == 6
    assert result["windows"][0] == {"window": 101, "app": "Visual Studio Code",
                                    "title": "notes.md - college - Visual Studio Code", "minimized": False}
    assert [window["window"] for window in result["windows"]] == [101, 102, 103, 104, 105, 106]
    assert screen["raised"] == []  # listing moves nothing


def test_windows_of_someone_elses_chrome_profile_are_not_there(screen: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """HD-27 (D-67): a friend's Chrome window (and one whose profile cannot be read) is never listed, shown or
    typed into; my own Chrome windows and other apps are."""
    monkeypatch.setattr("agent.screen_rules.MY_CHROME_PROFILES", frozenset({"Profile 3"}))
    mine = app_windows.AppWindow(201, "Google Chrome", "YouTube - Google Chrome", False, "chrome.exe")
    friends = app_windows.AppWindow(202, "Google Chrome", "Shalini - Gmail - Google Chrome", False, "chrome.exe")
    unknown = app_windows.AppWindow(203, "Google Chrome", "Drive - Google Chrome", False, "chrome.exe")
    screen["windows"] = [friends, unknown, mine, *WINDOWS]
    monkeypatch.setattr(screen_adapter, "chrome_profile", {201: "Profile3", 202: "Profile17"}.get)
    listed = [window["window"] for window in desktop_logic.list_windows()["windows"]]
    assert listed == [201, 101, 102, 103, 104, 105, 106]
    with pytest.raises(DesktopToolError, match="not open any more"):
        desktop_logic.switch_window("202")
    with pytest.raises(DesktopToolError, match="No open window matches"):
        desktop_logic.type_text("shalini", "hi")
    assert screen["raised"] == []


def test_switch_by_number(screen: dict) -> None:
    """DK-18: a minimized window is restored by raise_window; a closed one is a clear error."""
    result = desktop_logic.switch_window("105")
    assert result == {"dry_run": False, "shown": {"window": 105, "app": "Visual Studio Code", "minimized": True,
                                                  "title": "Claude Code - kairo - Visual Studio Code"}}
    assert screen["raised"] == [105]
    with pytest.raises(DesktopToolError, match="not open any more. Call list_windows again"):
        desktop_logic.switch_window("999")


@pytest.mark.parametrize(("words", "handle", "matching"), [
    ("kairo vs code", 103, 2),         # both kairo windows match all words: the most recent one
    ("claude kairo vs code", 105, 1),  # the one where Claude works
    ("Claude Code", 105, 1),
    ("chrome", 102, 2),                # the most recent Chrome window, and it says 2 matched
    ("my gmail window", 104, 1),       # "my" and "window" never count
    ("vscode college", 101, 1),
    ("files", 106, 1),                 # File Explorer
])
def test_switch_by_words(screen: dict, words: str, handle: int, matching: int) -> None:
    """DK-19: the window matching the most words; among equals, the one used most recently."""
    shown = desktop_logic.switch_window(words)["shown"]
    assert shown["window"] == handle and shown.get("matching_windows", 1) == matching
    assert screen["raised"] == [handle]


@pytest.mark.parametrize("words", ["whatsapp", "the window", "  ", "my app"])
def test_no_matching_window_is_a_clear_error(screen: dict, words: str) -> None:
    """DK-19: nothing is brought forward by a guess."""
    with pytest.raises(DesktopToolError, match="No open window matches .* Call list_windows"):
        desktop_logic.switch_window(words)
    assert screen["raised"] == []


@pytest.mark.parametrize("words", ["previous", "Back", "go back"])
def test_go_back_to_the_window_before(screen: dict, words: str) -> None:
    """DK-20: like Alt+Tab once."""
    assert desktop_logic.switch_window(words)["shown"]["window"] == 102


def test_dry_run_and_windows_saying_no(screen: dict) -> None:
    """DK-21"""
    assert desktop_logic.switch_window("gmail", dry_run=True)["would_show"]["window"] == 104
    assert screen["raised"] == []
    screen["windows_says_yes"] = False
    result = desktop_logic.switch_window("gmail")
    assert result["in_front"] is False and "taskbar button" in result["note"]


def test_no_windows_at_all(screen: dict) -> None:
    screen["windows"] = []
    with pytest.raises(DesktopToolError, match="No app windows are open"):
        desktop_logic.switch_window("chrome")
    screen["windows"] = WINDOWS[:1]
    with pytest.raises(DesktopToolError, match="no other window to go back to"):
        desktop_logic.switch_window("previous")


def test_real_program_names() -> None:
    """DK-23 canary: the name comes from the program's own description (Windows' version info)."""
    assert app_windows.description(sys.executable) == "Python"
    assert app_windows.app_name(os.getpid()) == "Python"
    assert app_windows.description(str(Path(__file__))) == ""  # not a program: no description
    assert app_windows.app_name(-1, "Settings") == "Settings"  # no such program: its window's title
