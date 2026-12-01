"""Checks on the Chrome extension itself and its Web Store package (D-36). Cases BR-22, BR-23, BR-40, BR-43."""

import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from servers import browser_setup

FOLDER = browser_setup.EXTENSION_DIR
MANIFEST = json.loads((FOLDER / "manifest.json").read_text(encoding="utf-8"))
SCRIPTS = {name: (FOLDER / name).read_text(encoding="utf-8") for name in ("background.js", "page.js", "options.js")}


# Chrome never accepts these as optional: it silently drops them, and asking for one fails with "Only permissions
# specified in the manifest may be requested" (developer.chrome.com, chrome.permissions). Seen 2026-12-01 (D-44).
NEVER_OPTIONAL = {"debugger", "declarativeNetRequest", "devtools", "experimental", "geolocation", "mdns", "proxy",
                  "tts", "ttsEngine", "wallpaper"}


def test_the_smallest_permissions() -> None:
    """BR-23: no email or identity; websites only as an optional permission, asked for on the extension's page.
    The debugger is a normal permission (D-44), used only while my "Act as a person" switch is on."""
    assert MANIFEST["manifest_version"] == 3
    assert MANIFEST["permissions"] == ["nativeMessaging", "tabs", "tabGroups", "scripting", "storage", "alarms",
                                       "debugger"]
    assert "host_permissions" not in MANIFEST
    assert MANIFEST["optional_host_permissions"] == ["http://*/*", "https://*/*"]
    assert all((FOLDER / path).exists() for path in MANIFEST["icons"].values())
    assert set(MANIFEST["icons"]) == {"16", "32", "48", "128"}


def test_nothing_chrome_refuses_is_asked_for_as_optional() -> None:
    """BR-40 (D-44): my "Allow" button failed because `debugger` can never be optional in real Chrome."""
    assert not NEVER_OPTIONAL & set(MANIFEST.get("optional_permissions", []))


def test_the_page_is_made_only_of_the_extensions_own_files() -> None:
    """BR-43: no script, style, font or picture from the internet (Web Store rule, and nothing leaves the PC),
    and every animation stops when Windows says "reduce motion"."""
    page = (FOLDER / "options.html").read_text(encoding="utf-8")
    style = (FOLDER / "options.css").read_text(encoding="utf-8")
    for source in re.findall(r'(?:src|href)="([^"]+)"', page):
        assert (FOLDER / source).is_file(), source
    assert not re.search(r"https?:|//[a-z]|@import", style)
    assert "prefers-reduced-motion: reduce" in style and "animation: none" in style
    assert 'role="switch"' in page and 'id="person"' in page and 'id="websites"' in page


def test_no_website_or_other_extension_can_message_it() -> None:
    """BR-22: no IDs in externally_connectable, and no listener for outside messages."""
    assert MANIFEST["externally_connectable"] == {"ids": []}
    for name, code in SCRIPTS.items():
        assert "onMessageExternal" not in code and "onConnectExternal" not in code, name
        assert "runtime.onMessage" not in code, name  # it listens to Kairo's bridge only


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_no_network_and_no_remote_code(name: str) -> None:
    """BR-22, BR-23: it talks only to the Kairo app through Native Messaging, and runs only its own code."""
    code = SCRIPTS[name]
    for banned in (r"\bfetch\(", r"XMLHttpRequest", r"WebSocket", r"\beval\(", r"new Function\(", r"importScripts\("):
        assert not re.search(banned, code), f"{name} uses {banned}"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_the_javascript_is_valid(name: str) -> None:
    subprocess.run(["node", "--check", str(FOLDER / name)], check=True, capture_output=True)


def test_the_options_page_shows_the_version_and_can_load_the_newest() -> None:
    """BR-35: I can see which version Chrome runs, and load the newest without chrome://extensions."""
    page = (FOLDER / "options.html").read_text(encoding="utf-8")
    assert 'id="version"' in page and 'id="reload"' in page
    assert "getManifest().version" in SCRIPTS["options.js"] and "runtime.reload()" in SCRIPTS["options.js"]


def test_the_web_store_package(tmp_path: Path) -> None:
    """BR-23: no development key (the Store refuses it) and no notes; everything else is inside."""
    package = browser_setup.package(out=tmp_path)
    with zipfile.ZipFile(package) as archive:
        names = set(archive.namelist())
        packaged = json.loads(archive.read("manifest.json"))
    assert "key" not in packaged and {key: value for key, value in MANIFEST.items() if key != "key"} == packaged
    assert {"background.js", "page.js", "options.html", "options.css", "options.js", "icons/kairo-128.png"} <= names
    assert not any(name.endswith(".md") for name in names)


def test_only_kairos_extension_may_start_the_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-24: the development ID from the manifest's key, plus the Web Store ID once published."""
    development = browser_setup.extension_id()
    assert re.fullmatch(r"[a-p]{32}", development)
    assert browser_setup.host_manifest()["allowed_origins"] == [f"chrome-extension://{development}/"]
    monkeypatch.setattr(browser_setup, "CHROME_STORE_EXTENSION_ID", "abcdefghijklmnopabcdefghijklmnop")
    assert browser_setup.host_manifest()["allowed_origins"][1] == "chrome-extension://abcdefghijklmnopabcdefghijklmnop/"
