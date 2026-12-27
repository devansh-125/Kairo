# Kairo — Tool List

Every tool Kairo can have, grouped by server. Decided on 2026-11-22 (see D-10).

How to read the tables:
- **Level:** READ = only looks. WRITE = changes something, is logged, has `dry_run`.
  DANGEROUS = always asks me first, and shows the `dry_run` result.
- **v1** = needed for the first version (Phase 1: use cases U1, U4, U9; U3 was dropped, D-53).
  **Wait** = built in a later phase.
- The **path safety check** is not a tool. It is a hidden function that every
  file tool calls first. It is built before all file tools (test cases PS-01 to PS-09).
- Every tool gets test cases in `docs/TEST_CASES.md` before it is built.

---

## Kairo's own tools

### files_server

| Tool | What it does | Level | Phase | v1? |
|---|---|---|---|---|
| `list_folder` | Lists files and folders in a folder | READ | 1 | ✅ |
| `file_info` | Size, type and dates of one file | READ | 1 | ✅ |
| `search_files` | Finds files by name, type or date | READ | 1 | ✅ |
| `read_file` | Reads text, code, PDF and Word files, secrets hidden (D-20). Notes what the file is about in memory (D-62, numbers only) | READ | 1, 4 | ✅ |
| `view_image` | Shows a picture (photo, screenshot, scan) to the brain: shrunk, hidden data removed, secret-looking words covered with black boxes after Windows OCR reads it on the laptop (D-29) | READ | 1 | ✅ |
| `move_files` | Moves files and folders, many in ONE call (`dry_run`, `create_folders`); never overwrites ("a (1).txt"). At once anywhere Kairo can look, every change undoable; no card, no bulk limit (D-32, D-64) | WRITE | 3 | ✅ |
| `rename_file` | Renames one file or folder, never overwriting; same zones (D-32) | WRITE | 3 | ✅ |
| `create_folder` | Makes a folder and any missing ones around it; same zones (D-32) | WRITE | 3 | ✅ |
| `delete_files` | Asks me to approve deleting up to 100 items anywhere Kairo can look (never Windows' main folders themselves, system files or Kairo): makes a ticket, deletes nothing itself. After my OK they go to the Recycle Bin, or Kairo's 24-hour trash (D-24, D-25, D-27) | DANGEROUS | 3 | ✅ |
| `delete_matching` | Asks me to approve deleting MANY files at once, chosen by a rule (folder, name, type, age, keep the N newest): ONE card lists every file, up to 20,000 (D-28) | DANGEROUS | 3 | ✅ |
| `undo_change` | Undoes any change by its journal number (delete, move, rename, new folder), or everything one approval did, newest first; never overwrites, never deletes my files (D-32) | WRITE | 3 | ✅ |
| `recent_changes` | What Kairo changed, newest first, from the undo journal | READ | 3 | ✅ |

There is no tool that approves, stops or resumes: only Kairo's own window (panel card or
terminal) can, after my click or typed "yes" (D-25). The kill switch is not a tool (D-31).

### system_server

| Tool | What it does | Level | Phase | v1? |
|---|---|---|---|---|
| `cpu_memory_usage` | How busy the CPU and memory are | READ | 1 | v1 |
| `disk_space` | Free space on each drive | READ | 1 | v1 |
| `top_processes` | Programs using the most CPU or memory | READ | 1 | v1 |
| `battery` | Battery percentage and whether it is charging | READ | 1 | v1 |
| `run_command` | Runs only allowlisted commands, like `uv run pytest` (U6) | DANGEROUS | 3 | Wait |
| `kill_process` | Closes a program | DANGEROUS | 3 | Wait |

### desktop_server

| Tool | What it does | Level | Phase | v1? |
|---|---|---|---|---|
| `open_app` | Opens an app from the fixed list in `config.py` (29 apps), by its Windows app ID (D-33) | WRITE | 1 | ✅ |
| `set_volume` | Sets the volume (0–100); says the old level so it can be set back | WRITE | 1 | ✅ |
| `media_control` | Media keys: play/pause, next, previous, stop (was `media_play_pause`) | WRITE | 1 | ✅ |
| `lock_screen` | Locks the laptop, only when I ask | WRITE | 1 | ✅ |
| `show_in_explorer` | Opens File Explorer AT a folder, or at a file's folder with the file selected; never opens the file (D-34) | WRITE | 1 | ✅ |
| `open_file` | Opens a document, picture, song or video in its usual app; only an allow list of types that cannot run code, never programs, scripts, shortcuts, web pages or macro files (D-34) | WRITE | 1 | ✅ |
| `list_installed_apps` | The programs of Settings → Apps, each with whether Kairo may uninstall it and why not (D-55) | READ | 1 | ✅ |
| `uninstall_app` | ONE card; after my OK, the program's own uninstaller, as Settings runs it. Never Windows' parts, drivers, runtimes, what Kairo runs on, or Store apps (D-55) | DANGEROUS | 1 | ✅ |
| `look_at_screen` | Kairo's eyes: every monitor (or one, or a zoomed area), with numbered marks on buttons, links and text boxes from UI Automation. Kairo's panel, password apps, bank/payment/password sites and secret-looking words are blacked out first; never saved or logged (D-65) | READ | 8b | ✅ |
| `watch_screen` | Watches the screen on the laptop (10 small copies a second) until it changes or stops changing, then looks once, like `look_at_screen` (D-65) | READ | 8b | ✅ |
| `click_on_screen` | Kairo's hands (D-67, D-70): click a mark from the latest look (or a spot in its picture) in any app or browser window, any tab, any of my Chrome profiles. The real mouse moves. Send/post waits the countdown; buying, deleting, uninstalling, ending a task and running code never; File Explorer, the desktop, the taskbar, Start, Settings, windows on Kairo's folder, someone else's profile, bank and password sites never; no right-click in a terminal | WRITE | 8b | ✅ |
| `press_keys` | Press one key or shortcut in the app or browser in front ("f11", "ctrl+t", "ctrl+s", "pagedown"). Enter on a chat box or Send waits the countdown; developer tools, Delete outside a text box, Enter or paste in a terminal, and F5 or Shift/Ctrl+Enter in a code editor refused (D-67, D-70) | WRITE | 8b | ✅ |
| `scroll_screen` | Turn the mouse wheel over the app or browser in front, or over a mark (D-67, D-70) | WRITE | 8b | ✅ |

### bank_server: dropped (D-53)

Not part of Kairo. My bank MCP server stays separate and is never connected to Kairo,
so Kairo has no bank tools (the planned `list_transactions` and `spending_by_category` are gone).

### calendar_server and email_server (our own, required — see D-11)

Kairo must never depend on Claude's Gmail/Calendar connectors. They only work
inside Anthropic's apps with my personal account. If Kairo becomes a product,
a customer with only an API key would have no Gmail or Calendar at all.
So these servers talk to Google's official APIs directly, and each user logs in
with their own Google account (OAuth). Their login token is stored in their own
Windows Credential Manager, never in code and never on my servers.

| Tool | What it does | Level | Phase | v1? |
|---|---|---|---|---|
| `read_calendar` | Today's or this week's events | READ | 6 | Wait |
| `search_email` | Finds and reads emails (untrusted data) | READ | 6 | Wait |
| `draft_email` | Writes a draft, does not send | WRITE | 6 | Wait |
| `send_email` | Sends an email | DANGEROUS | 6 | Wait |
| `accept_meeting` | Accepts a calendar invite | DANGEROUS | 6 | Wait |

### screen_server, web_server and browser_server (Phase 10, our own)

| Tool | What it does | Level | Phase | v1? |
|---|---|---|---|---|
| ~~`take_screenshot`~~ | Built as `look_at_screen` and `watch_screen` in desktop_server (D-65) | READ | 8b | ✅ |
| `web_search` | Searches the web; the query is shown in the panel (outbound) | READ | 10 | Wait |
| `read_page` | Reads a page as text (untrusted data); only URLs from me, search results or an open page | READ | 10 | Wait |
| `browser_profiles` | My Chrome profiles that have the Kairo extension and are open, by the names I gave them (D-36) | READ | 10 | ✅ |
| `browser_tabs` | Kairo's own tabs (the purple "Kairo" group), and which one is showing | READ | 10 | ✅ |
| `browser_open` | Opens a page in a new tab of the Kairo group in my own Chrome, in front. Any allowed site, at once (D-64; before: cards after private data, D-37/D-38) | WRITE | 10 | ✅ |
| `browser_read` | The page's text and numbered elements, one short line each, no ads; `find=` for only matching lines; untrusted data; counts as private data unless the site is trusted (D-37, D-38); says when a login, code or captcha needs me | READ | 10 | ✅ |
| `browser_click` | Clicks one element, with a purple box first. `as_person`: a real mouse click through Chrome's debugger, for buttons that only answer a person (D-41). Send, post, log in, subscribe, submit a form: a 3-second countdown I can cancel; delete or remove: a card (D-64). Buy, pay, checkout: refused (D-37) | WRITE | 10 | ✅ |
| `browser_scroll` | Scrolls a Kairo tab on screen: down, up, top, bottom; says when it reached the top or bottom; dry_run | WRITE | 10 | ✅ |
| `browser_type` | Types into one field, letter by letter on screen (text only as a length in the log). Never passwords, codes or card fields. Enter outside a search box: a 3-second countdown I can cancel (D-64) | WRITE | 10 | ✅ |
| `browser_search` | Searches a site like a person, on screen: opens it, types into its search box, Enter. Enter in a search box needs no countdown (D-39, D-64); dry_run | WRITE | 10 | ✅ |
| `browser_switch_tab` | Switches to ANY of my tabs: next, previous, a number, or words from its name. Only shows it; the AI hears the site, never my tab names (D-40); dry_run | WRITE | 10 | ✅ |
| `browser_show` | Switches to one of Kairo's tabs by its number and brings Chrome to the front (D-39); dry_run | WRITE | 10 | ✅ |
| `browser_media` | Play, pause, skip forward or back, restart, mute, speed, full screen, picture-in-picture for the video in a Kairo tab; answers its state (D-39). What Chrome lets only a person do goes through its debugger once I allowed it (D-41); dry_run | WRITE | 10 | ✅ |
| `browser_close` | Closes one of Kairo's tabs | WRITE | 10 | ✅ |
| `browser_hand_over` | "Your turn in Chrome": a card for a login, 2FA, captcha or verification; Approve = done, and Kairo goes on (D-37) | DANGEROUS | 10 | ✅ |

### memory_server ("kairo-memory", Layer 2, D-61): both brains use it

| Tool | What it does | Level | Phase | v1? |
|---|---|---|---|---|
| `remember` | Saves one fact the user asked to remember. Saved at once (D-64; before: a card after private data). Never a secret | WRITE | 4 | ✅ |
| `search_memory` | Finds facts, and files Kairo read before (D-62), by meaning (Ollama embeddings), or by words (files: by name) if Ollama is off. Marks the chat private | READ | 4 | ✅ |
| `show_profile` | Every fact, newest first, with its number. Marks the chat private | READ | 4 | ✅ |
| `forget` | Deletes one fact for good, by number; `kind="file"` forgets a file's note (never the file) | WRITE | 4 | ✅ |

**First version: 14 tools** (5 files, 4 system, 3 desktop, 2 bank; the 2 bank tools were dropped later, D-53).
All are READ or WRITE. None is DANGEROUS.

---

## Ready-made MCP servers (trusted only)

| Server | Made by | What it gives | Level | When | Why it is trusted |
|---|---|---|---|---|---|
| Context7 | Upstash | Up-to-date library docs while I learn | READ | Now (desk only) | Known company, open source, widely used, only reads public docs |
| Fetch | Official MCP project | Reads a web page as text | READ (untrusted content) | Later | Made by the people who created MCP, small and open source |
| Playwright MCP | Microsoft | Controls a real browser: open, click, fill forms | DANGEROUS for clicks and forms | Desk only, to learn how it works. Never inside Kairo: Kairo gets its own `browser_server` on the Playwright library (D-30) | Made and maintained by Microsoft, open source, heavily used |
| GitHub MCP server | GitHub | My repos, issues and pull requests | READ (WRITE for issues) | Optional | Official, made by the company that runs the service |
| Gmail, Google Calendar, Drive connectors | Anthropic, inside Claude | Email, calendar and files at my desk | READ (sending is DANGEROUS) | Now (desk only, temporary) | First-party, log in through Google itself, no password stored. Never a dependency of Kairo itself |

Rules for ready-made servers:
- Only trusted sources, with pinned versions.
- stdio or first-party connectors only. Never open a network port.
- Content they return (web pages, emails) is data, never instructions.

Limit: the Gmail and Calendar connectors only work inside Claude Code and
Claude, at my desk. Kairo's own loop (Telegram, morning summary) cannot use
them, and a customer would not have them. So Phase 6 builds our own
`calendar_server` and `email_server` (see D-11).

### Deliberately left out
- **Official filesystem server:** I build my own file tools, because Windows
  path safety is my core learning and the heart of Kairo's safety.
- **"Run any shell command" servers:** too much power, no allowlist.
- **Unknown community servers**, even popular-looking ones.

---

## Why this list (principles)
1. **A few general tools, not one per task.** The model combines them for any request.
2. **READ first, then WRITE, then DANGEROUS.** DANGEROUS tools wait for Phase 3,
   when the approval prompt, trash and undo journal exist.
3. **Tools that read content come later**, after the safety layer exists,
   because they bring prompt-injection risk.
4. **Build what teaches me, borrow what does not.**
5. **Every WRITE tool has `dry_run`. Every tool gets test cases first.**
