"""Kairo settings: which folders the tools are allowed to touch.

Every file tool imports its folders from here, so there is one single place to
change. Kairo itself can never edit this file: the protected zone in
servers/path_safety.py always refuses it (see D-07 and D-14).
"""

import os
from pathlib import Path

# The kairo folder: the folder this file lives in, as a full absolute path.
PROJECT_ROOT: Path = Path(__file__).resolve().parent

# Kairo's practice folder. Relative paths like "Downloads/a.pdf" start here (D-13).
SANDBOX: Path = PROJECT_ROOT / "sandbox"

# READ tools may look anywhere on these drives, except the blocked areas in
# path_safety.py (Kairo itself, secrets, Windows system, other users). See D-16.
# The sandbox comes first, so relative paths still mean the sandbox.
ALLOWED_ROOTS: list[Path] = [SANDBOX, Path("C:/"), Path("D:/")]

# Where Kairo may CHANGE things: anywhere READ can look, minus the same blocked areas (D-27, D-64).
# Moves, renames and new folders happen at once there (logged and undoable). Delete and uninstall ask
# me EVERY time on a card that shows exactly what will happen (D-25). agent/trash.py also protects
# Windows' main folders, system files and Kairo itself.
APPROVAL_ROOTS: list[Path] = [*ALLOWED_ROOTS]

# My own private folders that Kairo must never touch, on top of the built-in blocked areas.
# Example: Path(r"D:\Private")
EXTRA_BLOCKED: list[Path] = []

# Kairo's own data: the undo journal and its fallback trash (D-24). Outside the kairo
# folder, so it can never be pushed to GitHub, and inside AppData, which Kairo's tools
# can never open (path_safety.py blocks it).
DATA_DIR: Path = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Kairo"

# "Delete" sends files to the Windows Recycle Bin. Only files the Recycle Bin cannot
# safely keep go to Kairo's own trash instead, and are removed for good after this long.
TRASH_KEEP_HOURS: int = 24

# A DANGEROUS action waits this long for my approval, then its ticket expires (D-25):
# a plan from an hour ago may no longer be true, so Kairo must ask again.
APPROVAL_MINUTES: int = 10

# Sending (D-64): a click that sends, posts or submits, and Enter in a chat box or another app, waits this many
# seconds on screen ("Sending in 3..."), like Skydive. My Cancel click, a spoken "no" or Stop cancels it; otherwise
# it goes. It is not an approval: nobody has to say yes.
COUNTDOWN_SECONDS: int = 3

# My own Chrome profiles: their folder names in Chrome's "User Data" folder (chrome://version shows "Profile Path").
# Kairo's eyes and hands work only in these (D-67). A Chrome window of any other profile on this laptop (a friend's
# account) is blacked out on the screen, hidden from list_windows and never clicked or typed in. A window whose
# profile Kairo cannot read counts as someone else's. Edge, Brave and Firefox have no profiles of other people here.
MY_CHROME_PROFILES: frozenset[str] = frozenset({
    "Default", "Profile 3", "Profile 4", "Profile 7", "Profile 13", "Profile 15", "Profile 31", "Profile 33",
    "Profile 34", "Profile 36", "Profile 37",
})

# The kill switch (D-31): this key combination stops everything, from anywhere, while the desktop
# app runs. Kairo stays stopped until I press Resume.
KILL_SWITCH_KEY: str = "Ctrl+Alt+K"

# "Wake up Kairo" (D-45): while the desktop app runs, Kairo listens for its name on the laptop's BUILT-IN mic
# (never Bluetooth earbuds), on the laptop only, and starts a call. False: it never listens.
# Right-click the K button to pause it until the panel restarts.
WAKE_WORD: bool = True

# The voice lock (D-66): once my voiceprint exists (uv run python -m interfaces.voice --enroll), only MY voice can ask
# Kairo something or wake it; another person in the room can only stop it or cancel a send; a voice from the
# laptop's own speakers (a video) never counts. False: every voice counts, as before.
VOICE_LOCK: bool = True

# Which speech-to-text Kairo uses on the NVIDIA GPU (D-66). "hinglish": Oriserve's Whisper-Hindi2Hinglish-Apex,
# which writes Hindi the WhatsApp way ("ab youtube kholo"); "large-v3-turbo": OpenAI's own (Hindi in Devanagari).
HEAR_MODEL: str = "hinglish"

# Kairo's voice (D-68): a Kokoro voice made on this laptop ("af_heart" = American woman; others are listed in
# interfaces/kokoro.py), or "windows" for Windows' own voice. Download it once: uv run python -m interfaces.voice
# --download. Without it, Kairo uses Windows' voice.
VOICE: str = "af_heart"

# The brain (D-09, D-57). "claude_code": Claude Code with my Pro plan (agent/brain.py, D-15). "own_loop": Kairo's
# own agent loop (agent/loop.py) with a model on this laptop through Ollama, so nothing leaves the laptop.
# `.\kairo --own-loop` tries the own loop once without changing this. The terminal only, for now.
BRAIN: str = "claude_code"
OLLAMA_MODEL: str = "qwen3:8b"
OLLAMA_URL: str = "http://127.0.0.1:11434"  # Ollama's own address on this laptop; Kairo only connects to it

# Memory (D-61): facts I asked Kairo to remember, searched by meaning with a small embedding model in Ollama
# (`ollama pull nomic-embed-text`). Without Ollama, search falls back to words. Stored in %LOCALAPPDATA%\Kairo.
EMBED_MODEL: str = "nomic-embed-text"
MEMORY_FACT_CHARS: int = 500        # the longest fact Kairo remembers
PROFILE_CHARS: int = 2000           # how many characters of facts go into every question's system prompt (D-71)
# A meaning-search hit below this similarity is not shown. Measured with nomic-embed-text (2026-12-26): unrelated
# facts score 0.36-0.60 (median about 0.48), clear matches 0.65-0.80. So this only drops the clearly unrelated half;
# the best few go to the model, which judges them (scores are only meaningful compared with each other).
MEMORY_MIN_SCORE: float = 0.50

# Trusted websites (D-38). On these EXACT hosts Kairo opens pages, searches, clicks links and types into a
# search box without a card, even after the chat touched private data, and reading them does not make the
# chat "private". Only sites where what Kairo sends stays in my own account (a search, a video).
# Exact hosts, never whole sites: "www.google.com" (search) is trusted, "mail.google.com" (my Gmail) is not.
# Bank and payment sites stay refused even if one is added here (agent/web_rules.py checks them first).
TRUSTED_HOSTS: frozenset[str] = frozenset({
    "www.youtube.com", "youtube.com", "m.youtube.com", "music.youtube.com",
    "www.google.com", "google.com",
    "www.wikipedia.org", "en.wikipedia.org", "en.m.wikipedia.org",
})

# The Kairo Chrome extension's ID on the Chrome Web Store (D-36), once it is published ("" until then).
# Kairo's browser bridge accepts this ID and the development one (the key in browser_extension/manifest.json).
CHROME_STORE_EXTENSION_ID: str = ""

# open_app may only open these apps (D-33). Name -> Windows app ID (from PowerShell: Get-StartApps).
# The AI can only pass a name from this list, never a path or a command.
APPS: dict[str, str] = {
    # Work and browsers
    "VS Code": "Microsoft.VisualStudioCode",
    "Cursor": "Anysphere.Cursor",
    "Terminal": "Microsoft.WindowsTerminal_8wekyb3d8bbwe!App",
    "File Explorer": "Microsoft.Windows.Explorer",
    "Chrome": "Chrome",
    "Brave": "Brave",
    "Edge": "MSEdge",
    # Office and notes
    "Word": "Microsoft.Office.WINWORD.EXE.15",
    "Excel": "Microsoft.Office.EXCEL.EXE.15",
    "PowerPoint": "Microsoft.Office.POWERPNT.EXE.15",
    "Outlook": "Microsoft.OutlookForWindows_8wekyb3d8bbwe!Microsoft.OutlookforWindows",
    "Teams": "MSTeams_8wekyb3d8bbwe!MSTeams",
    "Notion": "com.electron.notion",
    # Media and chat
    "VLC": r"{6D809377-6AF0-444B-8957-A3773F02200E}\VideoLAN\VLC\vlc.exe",
    "YouTube": "com.google.android.youtube",
    "Windows Media Player": "Microsoft.Windows.MediaPlayer32",
    "WhatsApp": "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App",
    "Telegram": "TelegramMessengerLLP.TelegramDesktop_t4vj0pshhgkwm!Telegram.TelegramDesktop.Store",
    "Discord": "com.squirrel.Discord.Discord",
    "Zoom": "zoom.us.Zoom Video Meetings",
    # Windows tools
    "Notepad": "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App",
    "Calculator": "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
    "Settings": "windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel",
    "Snipping Tool": "Microsoft.ScreenSketch_8wekyb3d8bbwe!App",
    "Task Manager": "Microsoft.AutoGenerated.{923DD477-5846-686B-A659-0FCCD73851A8}",
    "Paint": "Microsoft.Paint_8wekyb3d8bbwe!App",
    "Photos": "Microsoft.Windows.Photos_8wekyb3d8bbwe!App",
    "Clock": "Microsoft.WindowsAlarms_8wekyb3d8bbwe!App",
}
