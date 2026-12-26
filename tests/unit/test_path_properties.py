"""Property-based tests for servers/path_safety.py, with Hypothesis. Cases PS-09 and PS-21 to PS-23
in docs/TEST_CASES.md.

A normal test checks one example I thought of. A property test states a rule that must hold for
EVERY path, and Hypothesis makes hundreds of random paths to try to break it. When one breaks the
rule, Hypothesis shrinks it to the smallest path that still breaks it, and prints that path.
On GitHub, where CI is set, Hypothesis's built-in "ci" profile makes the paths the same on every run.

check_path never creates or changes a file: these tests only work with path text.
"""

import os
import sys
from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from config import PROJECT_ROOT
from servers.path_safety import HOME, SYSTEM_FOLDERS, PathNotAllowedError, check_path

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="these rules are about Windows paths")

WHOLE_PC = [Path("C:/"), Path("D:/")]
ROOT_MARK = "<root>"  # replaced by the test's real root folder, which a strategy cannot know

# Pieces that mean something special to Windows, so the random paths hit the tricky cases often.
TRICKY_PARTS = [
    "..", ".", "...", ".. ", "x.", "x ", " ", "", "CON", "nul.txt", "com1", "C:", "c:x", "a:b",
    "~1", "PROGRA~1", "$Recycle.Bin", ".ssh", ".env", "AppData", "x.pem",
]
NAME = st.text(alphabet="abXY019 .-_~$", min_size=1, max_size=8)
PART = st.sampled_from(TRICKY_PARTS) | NAME
START = st.sampled_from(["", ROOT_MARK + "\\", "C:\\", "\\", "/", "\\\\server\\share\\", "\\\\?\\C:\\"])


@st.composite
def paths(draw: st.DrawFn) -> str:
    """A random path: a start (relative, inside the root, another drive, a network path...),
    then 1 to 6 parts, joined with \\ or /."""
    separator = draw(st.sampled_from(["\\", "/"]))
    return draw(START) + separator.join(draw(st.lists(PART, min_size=1, max_size=6)))


@pytest.fixture(scope="module")
def root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One allowed folder for all the random paths of this file, with a real subfolder in it."""
    folder = tmp_path_factory.mktemp("root")
    (folder / "Docs").mkdir()
    return folder


def check(text: str, root: Path) -> Path | None:
    """check_path with the root put in. None when the path is refused (refusing is always safe)."""
    try:
        return check_path(text.replace(ROOT_MARK, str(root)), [root])
    except PathNotAllowedError:
        return None


# deadline=None: how fast Windows answers is not what these tests check (antivirus can slow one path).
@settings(max_examples=1000, deadline=None)
@given(text=paths())
def test_random_paths_never_leave_the_root(root: Path, text: str) -> None:
    """PS-09: whatever the path, an allowed answer is always inside the allowed folder."""
    result = check(text, root)
    assert result is None or result.is_relative_to(root.resolve())


@settings(max_examples=1000, deadline=None)
@given(text=st.text(max_size=60) | paths())
@example(text="\x00")  # Hypothesis found this one: a NUL made check_path crash (D-52). Now tried every run.
def test_any_text_is_allowed_or_refused_never_a_crash(root: Path, text: str) -> None:
    """PS-21: any text at all gets a clear answer. Any error other than PathNotAllowedError
    (a ValueError from Python, an OSError from Windows) fails this test."""
    check(text, root)


BLOCKED_FOLDERS = [
    PROJECT_ROOT / "servers",          # Kairo itself (D-14)
    PROJECT_ROOT,
    HOME / ".ssh",                     # secrets (D-16)
    HOME / "AppData" / "Roaming",
    *SYSTEM_FOLDERS,                   # Windows itself
]


@settings(max_examples=500, deadline=None)
# rstrip(): check_path strips the spaces around the whole path first, so a LAST name ".. " is ".." (Hypothesis found
# "kairo\.. ", 2026-12-26: it means Desktop to Kairo and to Windows alike, and Desktop is allowed).
@given(folder=st.sampled_from(BLOCKED_FOLDERS), names=st.lists(NAME.filter(lambda name: name.rstrip() != ".."),
                                                                 max_size=4))
def test_blocked_folders_stay_blocked_whatever_follows(folder: Path, names: list[str]) -> None:
    """PS-22: a blocked folder followed by any names (with dots, spaces, ~ or $) is refused, even
    with the whole PC allowed. Only '..' may leave a folder, so it is not used here."""
    text = "\\".join([str(folder), *names])
    with pytest.raises(PathNotAllowedError):
        check_path(text, WHOLE_PC)


@settings(max_examples=1000, deadline=None)
@given(text=paths())
@example(text="0.")  # Hypothesis found this one: Kairo checked "0.", Windows would open "0" (D-52).
def test_windows_reads_the_checked_path_the_same_way(root: Path, text: str) -> None:
    """PS-23: os.path.abspath asks Windows itself to read the path. It must give back exactly the
    path Kairo checked, so Windows never quietly opens a different file (like 'x.' -> 'x')."""
    result = check(text, root)
    assert result is None or os.path.abspath(result) == str(result)
