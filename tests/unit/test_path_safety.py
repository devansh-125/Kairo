"""Unit tests for servers/path_safety.py. Cases PS-01 to PS-13 in docs/TEST_CASES.md.

Tests use pytest's tmp_path as the allowed folder, never the real sandbox.
PS-12 and PS-13 only check real kairo paths; they never create or change a file.
Every refusal test also checks the REASON, so a path refused for the wrong
reason still fails (lesson from the backslash bug, see DEVLOG).
"""

import subprocess
import sys
from pathlib import Path

import pytest

from config import PROJECT_ROOT, SANDBOX
from servers import path_safety
from servers.path_safety import PathNotAllowedError, check_path

DESKTOP = PROJECT_ROOT.parent
HOME = Path.home()
WHOLE_PC = [Path("C:/"), Path("D:/")]


# ---------- Allowed paths ----------


def test_relative_path_goes_inside_root(tmp_path: Path) -> None:
    """PS-01: 'a.txt' means a.txt inside the first allowed folder."""
    assert check_path("a.txt", [tmp_path]) == tmp_path.resolve() / "a.txt"


def test_capital_letters_are_allowed(tmp_path: Path) -> None:
    """PS-02: Windows ignores letter case, so the same folder in CAPITALS is allowed."""
    result = check_path(str(tmp_path).upper() + "\\A.TXT", [tmp_path])
    assert result.is_relative_to(tmp_path.resolve())
    assert result.name == "A.TXT"


def test_start_folder_does_not_matter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PS-11: the same request gives the same file, wherever Kairo is started from."""
    root = tmp_path / "root"
    elsewhere = tmp_path / "elsewhere"
    root.mkdir()
    elsewhere.mkdir()

    monkeypatch.chdir(elsewhere)
    first = check_path("a.txt", [root])
    monkeypatch.chdir(PROJECT_ROOT)
    second = check_path("a.txt", [root])

    assert first == second == root.resolve() / "a.txt"


def test_default_roots_come_from_config() -> None:
    """With no allowed_roots given, check_path uses the sandbox from config.py."""
    assert check_path("a.txt") == SANDBOX.resolve() / "a.txt"


# ---------- Refused: empty, outside, path tricks ----------


@pytest.mark.parametrize("path", ["", "   "])
def test_empty_path_is_refused(tmp_path: Path, path: str) -> None:
    """PS-03: an empty path would mean 'the current folder', so refuse it."""
    with pytest.raises(PathNotAllowedError, match="the path is empty"):
        check_path(path, [tmp_path])


@pytest.mark.parametrize("path", ["../x.txt", "Docs/../../x.txt", r"C:\NotKairo\x.txt"])
def test_path_outside_root_is_refused(tmp_path: Path, path: str) -> None:
    """'..' tricks and absolute paths outside the allowed folder are refused."""
    with pytest.raises(PathNotAllowedError, match="outside the allowed folders"):
        check_path(path, [tmp_path])


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows feature")
def test_junction_pointing_outside_is_refused(tmp_path: Path) -> None:
    """PS-04: a junction inside the root that points outside it is refused."""
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(root / "link"), str(outside)],
        check=True,
        capture_output=True,
    )

    with pytest.raises(PathNotAllowedError, match="outside the allowed folders"):
        check_path("link/x.txt", [root])


def test_short_8_3_name_is_refused(tmp_path: Path) -> None:
    """PS-05: PROGRA~1 is expanded to 'Program Files' first, so it is caught as a system folder."""
    with pytest.raises(PathNotAllowedError, match="Windows system folder"):
        check_path(r"C:\PROGRA~1\x.txt", [Path("C:/")])


# ---------- Refused: Windows tricks ----------


@pytest.mark.parametrize("path", ["a.txt:secret", "Docs/a.txt:secret"])
def test_hidden_data_stream_is_refused(tmp_path: Path, path: str) -> None:
    """PS-06: 'a.txt:secret' would write to a hidden stream inside a.txt."""
    with pytest.raises(PathNotAllowedError, match="only allowed after a drive letter"):
        check_path(path, [tmp_path])


@pytest.mark.parametrize("path", ["CON", "NUL", "Downloads/nul.txt", "con.txt", "COM1", "lpt9.log"])
def test_reserved_device_name_is_refused(tmp_path: Path, path: str) -> None:
    """PS-07: names like CON or NUL talk to hardware, not the disk."""
    with pytest.raises(PathNotAllowedError, match="reserved Windows device name"):
        check_path(path, [tmp_path])


@pytest.mark.parametrize(
    "path",
    [r"\\?\C:\Windows\x.dll", r"\\.\C:\x.txt", r"\\server\share\x.txt", "//server/share/x.txt"],
)
def test_special_prefix_is_refused(tmp_path: Path, path: str) -> None:
    """PS-08: device paths and network paths are refused."""
    with pytest.raises(PathNotAllowedError, match="network and device paths"):
        check_path(path, [tmp_path])


@pytest.mark.parametrize("path", ["C:secret.txt", r"c:Docs\a.txt"])
def test_drive_relative_path_is_refused(tmp_path: Path, path: str) -> None:
    """PS-10: 'C:secret.txt' depends on hidden state (the current folder of drive C)."""
    with pytest.raises(PathNotAllowedError, match="slash after the drive letter"):
        check_path(path, [tmp_path])


@pytest.mark.parametrize("path", ["token.json.", "notes.txt \\x.txt", r"Docs.\a.txt", r"...\x.txt", "a /b.txt"])
def test_name_ending_with_a_dot_or_space_is_refused(tmp_path: Path, path: str) -> None:
    """PS-20 (D-52): Windows silently drops a dot or space at the end of a name, so 'token.json.'
    would open token.json: Kairo would check one name while Windows uses another."""
    with pytest.raises(PathNotAllowedError, match="ends with a dot or a space"):
        check_path(path, [tmp_path])


@pytest.mark.parametrize("path", ["./a.txt", "Docs/../a.txt", r"Docs\..\.\a.txt"])
def test_dot_and_dot_dot_still_work(tmp_path: Path, path: str) -> None:
    """PS-20: '.' (this folder) and '..' (the folder above) are not names, so they stay allowed."""
    assert check_path(path, [tmp_path]) == tmp_path.resolve() / "a.txt"


def test_no_allowed_folders_is_refused() -> None:
    """An empty allowed list means nothing is allowed, never everything."""
    with pytest.raises(PathNotAllowedError, match="no allowed folders"):
        check_path("a.txt", [])


# ---------- Protected zone: Kairo itself (D-14) ----------


@pytest.mark.parametrize(
    "path",
    [
        str(PROJECT_ROOT / "config.py"),
        str(PROJECT_ROOT / "servers" / "path_safety.py"),
        str(PROJECT_ROOT / "logs" / "activity.jsonl"),
        str(PROJECT_ROOT),
        str(PROJECT_ROOT / "config.py").upper(),
        str(PROJECT_ROOT / "sandbox" / ".." / "config.py"),
    ],
)
def test_kairo_itself_is_refused_even_with_desktop_allowed(path: str) -> None:
    """PS-12: with the whole Desktop allowed, Kairo's own files are still refused."""
    with pytest.raises(PathNotAllowedError, match="part of Kairo itself"):
        check_path(path, [DESKTOP])


@pytest.mark.parametrize(
    "path",
    [PROJECT_ROOT / "sandbox" / "a.txt", DESKTOP / "shop-app" / "app.py"],
)
def test_sandbox_and_other_projects_allowed_with_desktop_allowed(path: Path) -> None:
    """PS-13: the protected zone blocks only Kairo, not the sandbox or other projects."""
    assert check_path(str(path), [DESKTOP]) == path.resolve()


# ---------- Whole PC allowed, minus blocked areas (D-16) ----------


@pytest.mark.parametrize(
    "path",
    [
        r"C:\Windows\System32\x.dll",
        r"C:\Program Files\x.exe",
        r"C:\Program Files (x86)\x.exe",
        r"C:\ProgramData\x.txt",
        r"C:\$Recycle.Bin\x.txt",
        r"C:\System Volume Information\x",
        r"D:\$RECYCLE.BIN\x.txt",
        r"c:\windows\x.dll",
        str(HOME / "NTUSER.DAT"),
    ],
)
def test_windows_system_is_refused(path: str) -> None:
    """PS-14: Windows system folders are refused, even with the whole PC allowed."""
    with pytest.raises(PathNotAllowedError, match="Windows system folder"):
        check_path(path, WHOLE_PC)


@pytest.mark.parametrize(
    "path",
    [
        str(HOME / ".ssh" / "id_rsa"),
        str(HOME / ".aws" / "credentials"),
        str(HOME / ".claude.json"),
        str(HOME / "AppData" / "Roaming" / "x.txt"),
        str(HOME / "AppData" / "Local" / "Google" / "Chrome" / "User Data" / "Login Data"),
        r"C:\backup\.ssh\id_rsa",
        str(HOME / "Desktop" / "shop-app" / ".env"),
        str(HOME / "Desktop" / "server.pem"),
        str(HOME / ".kaggle" / "kaggle.json"),
        str(HOME / ".codex" / "auth.json"),
        str(HOME / ".gemini" / "oauth_creds.json"),
        str(HOME / ".config" / "gh" / "hosts.yml"),
        str(HOME / ".bash_history"),
        str(HOME / ".some_new_tool" / "token.txt"),
        # PS-19: added when read_file arrived, because now contents can be read, not only names
        str(HOME / "Desktop" / "shop-app" / "secrets.toml"),
        str(HOME / "Downloads" / "client_secret_1234.apps.googleusercontent.com.json"),
        str(HOME / "Desktop" / "bot" / "token.json"),
        str(HOME / "Documents" / "server.ppk"),
        r"D:\android\release.keystore",
    ],
)
def test_secrets_are_refused(path: str) -> None:
    """PS-15: keys, passwords and logins are refused, wherever they are."""
    with pytest.raises(PathNotAllowedError, match="may hold secrets"):
        check_path(path, WHOLE_PC)


@pytest.mark.parametrize("path", [r"C:\Users\SomeoneElse\Desktop\x.txt", r"C:\Users\Default\x.txt"])
def test_other_users_are_refused(path: str) -> None:
    """PS-16: other people's folders on this PC are refused."""
    with pytest.raises(PathNotAllowedError, match="another user"):
        check_path(path, WHOLE_PC)


def test_extra_blocked_folder_from_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """PS-17: a private folder I add to EXTRA_BLOCKED in config.py is refused."""
    monkeypatch.setattr(path_safety, "EXTRA_BLOCKED", [Path(r"D:\Private")])
    with pytest.raises(PathNotAllowedError, match="blocked in config.py"):
        check_path(r"D:\Private\diary.txt", WHOLE_PC)


@pytest.mark.parametrize(
    "path",
    [
        HOME / "Desktop" / "x.txt",
        HOME / "Downloads" / "a.pdf",
        HOME / "AppData" / "Local" / "Temp" / "x.txt",
        HOME / "Desktop" / "shop-app" / ".github" / "ci.yml",  # dot folders deeper inside projects are fine
        HOME,
        Path(r"C:\Users"),
        Path(r"C:\Users\Public\x.txt"),
        Path(r"C:\SomeFolder\x.txt"),
        Path(r"D:\Movies\x.mp4"),
    ],
)
def test_normal_places_on_the_pc_are_allowed(path: Path) -> None:
    """PS-18: everything else on C: and D: is allowed, with no folder list to write."""
    assert check_path(str(path), WHOLE_PC) == path.resolve()
