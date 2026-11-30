"""One-time setup: tell Chrome where Kairo's browser bridge is (Native Messaging, D-36).

Run once:   uv run python -m servers.browser_setup          (undo:  ... --remove)
Web Store:  uv run python -m servers.browser_setup --package   (the zip to upload, see browser_extension/STORE.md)
It writes the bridge's registration file (in %LOCALAPPDATA%\\Kairo\\browser) and one registry
entry under MY user only (HKEY_CURRENT_USER, no admin), which Chrome reads to find it. Only the
extension with Kairo's fixed ID may start the bridge (allowed_origins). Then, in each Chrome profile
I want Kairo to use: chrome://extensions → Developer mode → Load unpacked → the browser_extension folder.
"""

import base64
import hashlib
import json
import sys
import winreg
import zipfile
from pathlib import Path

from config import CHROME_STORE_EXTENSION_ID, PROJECT_ROOT
from servers.browser_host import HOST_NAME, bridge_dir

EXTENSION_DIR = PROJECT_ROOT / "browser_extension"
BRIDGE_PROGRAM = PROJECT_ROOT / "servers" / "browser_host.cmd"
REGISTRY_KEY = rf"Software\Google\Chrome\NativeMessagingHosts\{HOST_NAME}"
DIST = PROJECT_ROOT / "dist"
NOT_PACKAGED = {".md"}  # store notes and the privacy policy are for the listing, not inside the extension


def extension_id(manifest_file: Path = EXTENSION_DIR / "manifest.json") -> str:
    """The extension's ID, worked out from the public key in its manifest (Chrome does the same)."""
    key = base64.b64decode(json.loads(manifest_file.read_text(encoding="utf-8"))["key"])
    return "".join("abcdefghijklmnop"[int(digit, 16)] for digit in hashlib.sha256(key).hexdigest()[:32])


def extension_ids() -> list[str]:
    """The development ID (unpacked, from the manifest's key), and the Web Store ID once published."""
    return [extension_id()] + ([CHROME_STORE_EXTENSION_ID] if CHROME_STORE_EXTENSION_ID else [])


def host_manifest() -> dict[str, object]:
    """What Chrome reads: which program to start, and which extensions may start it (only Kairo's)."""
    return {"name": HOST_NAME, "description": "Kairo's browser bridge", "path": str(BRIDGE_PROGRAM),
            "type": "stdio", "allowed_origins": [f"chrome-extension://{one}/" for one in extension_ids()]}


def package(folder: Path = EXTENSION_DIR, out: Path = DIST) -> Path:
    """The zip to upload to the Chrome Web Store: everything but the development key and the notes."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest.pop("key", None)  # the Web Store refuses a key: it gives the extension its own ID
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"kairo-chrome-extension-{manifest['version']}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")
        for file in sorted(folder.rglob("*")):
            if file.is_file() and file.name != "manifest.json" and file.suffix.lower() not in NOT_PACKAGED:
                archive.write(file, file.relative_to(folder).as_posix())
    return target


def install() -> Path:
    manifest_file = bridge_dir() / f"{HOST_NAME}.json"
    manifest_file.parent.mkdir(parents=True, exist_ok=True)
    manifest_file.write_text(json.dumps(host_manifest(), indent=2), encoding="utf-8")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REGISTRY_KEY) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest_file))
    return manifest_file


def remove() -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REGISTRY_KEY)
    except FileNotFoundError:
        pass
    (bridge_dir() / f"{HOST_NAME}.json").unlink(missing_ok=True)


def main() -> None:
    if "--package" in sys.argv:
        print(f"Web Store package: {package()}  (upload it, then see browser_extension/STORE.md)")
        return
    if "--remove" in sys.argv:
        remove()
        print("Removed. Chrome can no longer start Kairo's browser bridge.")
        return
    manifest_file = install()
    print(f"Chrome can now start Kairo's browser bridge ({manifest_file}).\n")
    print("In EACH Chrome profile you want Kairo to use:")
    print("  1. Open chrome://extensions and turn on Developer mode (top right).")
    print(f"  2. Load unpacked -> choose {EXTENSION_DIR}")
    print(f"  3. Check the extension's ID is {extension_id()}")
    print("  4. Its options page opens (or click the purple K in the toolbar): name the profile (like Personal)")
    print('     and press "Allow on websites".')
    print("  5. Restart Chrome once, so it starts Kairo's bridge.")


if __name__ == "__main__":
    main()
