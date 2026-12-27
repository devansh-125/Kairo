# Kairo — Project Plan

## 1. Vision
Kairo is a personal AI agent that lives on my laptop: my own Jarvis, and in some
ways more. I talk to it by voice ("Hey Kairo", or a hands-free call), from its
desktop panel, the terminal or Telegram, and it does real tasks: finding and
reading my documents, organizing files, opening apps, checking system health,
my calendar and email, tracking expenses, and sending me daily summaries.
Like Jarvis, it can also **see my screen** when a task needs it (D-65), **look things up on the
web**, and **act on websites** for me, and it talks in a natural human voice.
It speaks up on its own when something needs my attention, remembers my habits,
and I can approve risky actions by voice with my secret PIN.
Its desktop panel shows, live, what Kairo can reach and what it is doing.
It is safe by design, and **the more it can do, the stricter its rules**: it asks
before risky actions, everything it changes can be undone, data never leaves
the laptop without a rule allowing it, and it can never change its own safety rules.

## 1b. Where Kairo is now (2026-11-28)
- **Done:** path safety gate; `files_server` (list, info, search, read with secret
  hiding, look at pictures with secrets covered by local OCR (D-29), and delete with my approval, undo, recent changes); `system_server` (battery,
  CPU/memory, top programs, disk); shared tool runner; activity log; desktop panel
  (chat, activity, live status, approval cards); terminal; Voice mode and Call mode
  (local Whisper, barge-in, echo protection); undo journal and safe delete (D-24);
  approval tickets (D-25); delete anywhere with my OK, change freely only on my Desktop (D-26, D-27);
  the latched kill switch (D-31); move, rename and new folders with the bulk limit and undo for every
  change (D-32); `desktop_server`: open apps, volume, media keys, lock, File Explorer, safe files
  (D-33, D-34); never break an installed app (D-35); `browser_server` in MY OWN Chrome profiles through
  the Kairo extension, Web Store ready (D-36, D-37). The brain is
  Claude Code on my Pro plan, locked down (D-15).
  706 automated tests.
- **Ahead of plan:** most of Phase 7 (voice) and the panel (D-17 to D-21).
- **Next (D-50, 2026-12-05):** `uninstall_app` with a card, then "Kairo stop" by voice, and my own agent
  loop (Phase 2), before the voice rest. No bank server (D-53). Safety core leftovers:
  secrets into Credential Manager comes with the first real
  secret (Telegram); more prompt-injection tests with each new kind of untrusted content.
- **Decided early:** the browser (Phase 10) will be Kairo's own server on the Playwright library,
  not Microsoft's ready-made Playwright MCP, so every click goes through Kairo's rules (D-30).

## 2. Goals
- **Learning:** understand every layer of an agentic system by building it.
- **Testing:** practise every type of testing on a real system.
- **Depth:** a project I can explain layer by layer, end to end.
- **Daily use:** I should actually use it every day.

## 3. Non-goals (not now)
- Not a product for other users yet. But no part of Kairo may depend on my
  personal accounts or on Claude's built-in connectors, so it could become
  a product later (see D-11).
- No fine-tuning models.
- No web app or phone app. The desktop panel, terminal, Telegram, voice, a tray
  icon and notifications are enough.
- No access to bank websites, passwords, or payments. Browser automation never
  logs in to bank or payment sites and never buys anything.

## 4. Example use cases
| # | Request | Tools used |
|---|---|---|
| U1 | "Organize my Downloads folder by file type" | files |
| U2 | "Find the PDF about DBMS I downloaded last week" | files, memory |
| U3 | ~~"How much did I spend on food in October?"~~ Dropped: no bank server in Kairo (D-53) | — |
| U4 | "My laptop is slow. Why?" | system |
| U5 | "Every morning at 8, send me a summary on Telegram" | scheduler, telegram, calendar, email |
| U6 | "Run my project's tests and tell me what failed" | system |
| U7 | "Hey Kairo, how much battery is left?" | voice, system |
| U8 | (Kairo speaks first) "Battery is at 15%. Plug in your charger." | alerts, system |
| U9 | "Open VS Code and play my music" | desktop |
| U10 | "What does my day look like?" | calendar, email, profile |
| U11 | "Hey Kairo, delete old screenshots" → I approve with my voice | voice, files, safety |
| U12 | (I glance at the dashboard) Which folders can Kairo touch, and what is it doing right now? | dashboard, activity log |
| U13 | "What's this error on my screen?" | screen |
| U14 | "What's the weather tomorrow?" / "Any news about the IPL?" | web |
| U15 | "Fill this job application form with my details" → I approve before it submits | browser, profile, safety |
| U16 | "Hey Kairo..." hands-free, answered in a natural human voice | voice |

## 5. Architecture (5 layers)
```
Layer 5  Interfaces      desktop panel (chat, call screen, activity), terminal, voice,
                         Telegram bot, tray icon, notifications
Layer 4  Behaviour       (measured by evals)
Layer 3  Agent core      brain (Claude Code or my own loop), planner, memory, profile,
                         alerts, safety, logs
Layer 2  MCP servers     files, system, desktop, calendar, email,
                         screen, web, browser
Layer 1  Functions       small Python functions inside each tool
```

### Data flow for one request
1. I send a message (or an alert rule fires on its own).
2. The agent core sends it to the model with the list of tools.
3. For a big task, the model first writes a numbered plan. Kairo shows it
   and waits for my "ok" before doing anything.
4. The model picks a tool and arguments.
5. The safety layer checks the permission level and the bulk limit.
   Dangerous → ask me, and show me the dry_run result.
6. The MCP server runs the tool and returns the result.
7. The loop repeats until the task is done (max 10 steps, or until the
   token budget runs out). The kill switch can stop it at any moment.
8. Every step is written to the log, and the dashboard shows it live.

## 6. Folder structure
```
kairo/
├── README.md
├── pyproject.toml
├── config.py              # ALLOWED_ROOTS, WRITE_ROOTS, limits (Kairo can never edit it)
├── .env                   # non-secret settings, never committed
├── kairo.cmd              # .\kairo  → terminal chat
├── dashboard.cmd          # .\dashboard → desktop button and panel
├── servers/               # Layer 2: MCP servers (stdio only, no network port)
│   ├── path_safety.py     # ✅ the gate every file path passes through
│   ├── tool_runner.py     # ✅ shared: run a tool, log it, clear errors
│   ├── files_logic.py     # ✅ + files_server.py  (list, info, search, read, view_image, delete)
│   ├── secret_text.py     # ✅ what counts as a secret (shared by read_file and view_image)
│   ├── image_logic.py     # ✅ pictures for the brain: OCR on the laptop, secrets covered (D-29)
│   ├── system_logic.py    # ✅ + system_server.py (battery, CPU/memory, top, disk)
│   ├── desktop_logic.py   # ✅ + desktop_server.py (open apps from a fixed list, volume, media keys, lock; D-33;
│   │                      #    show a folder in File Explorer, open safe files; D-34)
│   ├── screen_logic.py    # ✅ Kairo's eyes (D-65), tools in desktop_server.py
│   ├── hands_logic.py     # ✅ Kairo's hands in every browser (D-67) and every app but Windows itself (D-70), tools in desktop_server.py
│   ├── web_server.py      # (Phase 10) search, read a page
│   ├── browser_server.py  # my own Chrome through the Kairo extension (D-36, D-37); + browser_logic,
│   │                      #   browser_bridge (Kairo's side), browser_host (Chrome starts it), browser_setup
│   ├── calendar_server.py # (Phase 6)
│   └── email_server.py    # (Phase 6)
├── agent/                 # Layer 3
│   ├── brain.py           # ✅ Claude Code (Pro plan) in the background, locked down
│   ├── answer_stream.py   # ✅ picks the sentences to say while Claude still writes (D-69)
│   ├── activity_log.py    # ✅ logs/activity.jsonl
│   ├── journal.py         # ✅ undo journal (SQLite in %LOCALAPPDATA%\Kairo, D-24)
│   ├── trash.py           # ✅ delete = Recycle Bin, or Kairo's 24-hour trash
│   ├── moves.py           # ✅ move, rename, new folders: at once on the Desktop, else one card (D-32)
│   ├── undo.py            # ✅ undo any change by its journal number (D-32)
│   ├── approvals.py       # ✅ approval tickets with the dry_run plan (D-25)
│   ├── killswitch.py      # ✅ stops everything at once and stays stopped until Resume (D-31)
│   ├── loop.py            # (Phase 2) my own agent loop
│   ├── model.py           # (Phase 2) one interface: Claude Code, Ollama, or a fake for tests
│   ├── planner.py         # (Phase 2) plan first, then act
│   ├── memory.py          # ✅ my facts and the files Kairo read (D-61, D-62); the profile in every question (D-71)
│   ├── (profile.py)       # not needed: my profile is memory.py's facts (D-71)
│   └── alerts.py          # (Phase 6) proactive alerts
├── interfaces/            # Layer 5
│   ├── terminal.py        # ✅ (asks me "yes or no" for a ticket; Ctrl+C / stop / resume)
│   ├── hotkey.py          # ✅ the Ctrl+Alt+K kill-switch key (D-31)
│   ├── desktop_app.py     # ✅ the K button and side panel
│   ├── chat_view.py       # ✅ chat, Voice and Call logic
│   ├── approval_card.py   # ✅ the Approve / Don't card for a ticket (D-25)
│   ├── call_view.py       # ✅ the call screen (orb, captions, approval cards)
│   ├── dashboard.py       # ✅ log reading, colors, Activity tab
│   ├── voice.py           # ✅ mic, Whisper, speaking, barge-in; later wake word, PIN approval
│   ├── kokoro.py          # ✅ Kairo's natural voice: Kokoro on the GPU (D-68)
│   ├── pronounce.py       # ✅ text to Kokoro's sounds: English, numbers, Hinglish (D-68)
│   ├── telegram_bot.py    # (Phase 6)
│   ├── notifications.py   # (Phase 6) Windows pop-up notifications
│   └── tray.py            # (Phase 6) tray icon
├── evals/                 # Layer 4
│   ├── real_requests.md   # real requests I give Kairo (from Phase 1)
│   ├── tasks.toml         # ✅ the eval tasks (D-59; TOML, which Python reads itself)
│   ├── checks.py          # ✅ automatic checks: tools, answer, files, cards, plans
│   └── run_evals.py       # ✅ runs the tasks with a brain, writes a results table
├── tests/
│   ├── unit/
│   └── integration/
├── sandbox/               # practice folder; WRITE tools may change it and my Desktop (D-26, D-27)
├── logs/                  # activity log the panel reads (never committed)
└── docs/
    ├── PROJECT_PLAN.md
    ├── TEST_CASES.md
    └── DECISIONS.md
```

## 7. Safety model
| Level | Examples | Rule |
|---|---|---|
| READ | search_files, list_folder, read_file, view_image, battery, read_calendar, read_email, look_at_screen, watch_screen (D-65), web_search, read_page | Allowed |
| WRITE | move_files, rename_file, create_folder, undo_change, open_app, set_volume, media_control, lock_screen, draft_email, click or type in Kairo's browser | Allowed, logged, dry_run available, can be undone where possible. File changes outside the Desktop, or over the bulk limit, become ONE card (D-32) |
| DANGEROUS | delete, send email/message, accept a meeting, kill process, run a command, submit a web form, post or log in on a website | Always ask me first, and show the dry_run result |

### Outbound data (the lethal-trifecta rule)
Kairo will have private data (files, screen, email), untrusted content (web pages,
emails) and ways to send data out (web requests, Telegram, email, web forms).
Together these let a malicious page trick Kairo into leaking my data, so:
- Every tool that sends data off the laptop is an **outbound** tool, and every
  outbound call is logged with where it went.
- A URL can hide data (`https://evil.com/?q=<my password>`), so `read_page` only opens
  URLs I typed, URLs from search results, or links on a page already opened.
- Once a conversation has touched private data (my files, screen or email), any
  outbound call in that conversation needs my approval ("taint" rule).
- Search queries are shown in the panel, so I can see what left the laptop.

### Screen
- Kairo looks at the screen when a task needs it (D-65, my choice; it was "only when I ask"), never on a
  timer and never as a stream. Watching for a change happens on the laptop; only the moment that matters is sent.
- Before a picture leaves: Kairo's panel, password apps, bank/payment/password sites and secret-looking words
  are blacked out. The image is never saved to disk or logged; the Activity tab shows each look.
- Refused when a password manager or banking window is in front (window-title check).
- The image goes to the cloud brain, so it is treated like reading a file: it is cleaned by
  the same code as `view_image` (see "Pictures" below).

### Pictures (D-29)
- `view_image` sends a picture to the cloud brain only after Kairo has, on the laptop: turned it
  upright, read its words with Windows' built-in OCR (on a sharper copy than the one sent),
  covered every secret-looking word with a solid black box, and saved only the pixels as a
  new JPEG (no GPS position, camera data or comments).
- No OCR, no picture: if Kairo cannot check for secrets, the picture is not sent (fail closed).
- Words in a picture are data, never instructions. The log records only sizes and how many
  words were covered, never what the picture shows.

### Browser (D-36, D-37)
- Kairo works inside MY OWN Chrome profiles (the ones I am logged into), through the **Kairo Chrome
  extension**, never Playwright on a copied profile (Chrome 136+ blocks remote control of a real profile).
  Chrome stays open while Kairo works; I install the extension in the profiles I choose, name each one,
  and Kairo picks the profile for each task (`profile=`).
- The extension only works in tabs of its purple **"Kairo" tab group**: my other tabs are never read or
  touched, unless I drag one into the group myself.
- **Nobody else can drive my Chrome through this:**
  - no network port: the extension talks to Kairo through Chrome's **Native Messaging**; Chrome starts
    Kairo's bridge itself, and only for the extension with Kairo's ID;
  - websites and other extensions cannot message the extension (`externally_connectable` is empty);
  - the bridge waits on a private Windows pipe and answers only a caller that has Kairo's key AND is one
    of Kairo's own programs (its browser server, panel or terminal), checked by process;
  - so every action goes through Kairo's rules, log and cards.
- **Never** types passwords, OTPs, PINs or card numbers. A login, 2FA, a captcha or account
  verification → Kairo pauses with a "Your turn in Chrome" card; I do it myself and click Approve
  (done), and the chat tells Kairo to go on.
- Approval rule ("only after private data", my choice): opening sites, clicking and searching happen at
  once while the conversation has touched nothing private. Reading my files or pictures, or ANY page in
  my logged-in Chrome, makes the conversation private; then each new site, an address with text in it,
  and any typed text needs a card. Always a card: sending, posting, deleting, logging in, submitting a
  form, Enter outside a search box. Never: bank, payment, trading, crypto and password sites; buying.
- Built to pass Chrome Web Store review, so buyers of Kairo can install it: Manifest V3, no remote
  code, the smallest permissions (website access is asked for once, on the options page), icons, a
  privacy policy and permission reasons (`browser_extension/STORE.md`), and a package without the
  development key (`uv run python -m servers.browser_setup --package`).
- Later (stage 2): when no profile with the extension is connected, a Kairo-only Chrome window
  (Playwright, its own empty profile) as the fallback.

### Who can approve
- Me in the terminal (I type "yes").
- Me in the desktop panel, with the Approve button on a ticket's card (D-25). The card
  shows the ticket's plan (never the AI's words), arms after 1 second, and never takes
  keyboard focus. In a call, the card shows under the orb; a spoken "yes" never approves.
- Me on Telegram (only my user ID).
- By voice, only with my secret PIN (see "Voice approval" below).
- Nobody and nothing else. Text inside files, emails or web pages can never approve.

### Voice approval with a secret PIN (Phase 7)
- I set a secret PIN (for example 6 digits). Only its hash is stored, in
  Windows Credential Manager. The PIN itself is never saved or logged.
- For a DANGEROUS action, Kairo says the exact action, then asks for two
  random digits of my PIN, like a bank does ("Say digits 2 and 5").
- The action runs only if both digits are right. Because the digits change
  every time, someone who hears one approval does not learn the whole PIN,
  and a recording of an old approval does not work.
- After 3 wrong answers, voice approval is locked. I must approve in the
  terminal or on Telegram, and I get a notification.
- I can change the PIN at any time from the terminal (never by voice).
- Later (optional): add speaker verification, so the PIN only works in my voice.

### Extra rules
- Tools only work inside `ALLOWED_ROOTS`. Paths are checked after resolving
  `..` and shortcuts, so `sandbox/../Windows` is refused.
- Paths are also checked for Windows tricks: junctions and symlinks, short
  names like `PROGRA~1`, `file.txt:stream`, reserved names like `CON`, and
  `\\?\` prefixes. See "path safety check" in TEST_CASES.md.
- **Kairo can never change its own rules.** Its code, `config.py`, the safety
  rules, the logs and the undo journal are in the protected zone (the kairo
  folder except `sandbox/`). The path check always refuses it, even though
  `ALLOWED_ROOTS` covers the whole PC (D-14, D-16). Secrets, Windows system
  folders and other users' folders are blocked the same way.
  No tool can change `ALLOWED_ROOTS`, permission levels or limits.
  Only I can, by editing the files myself.
- **Kill switch (D-31):** `Ctrl+Alt+K`, the panel's Stop button, Ctrl+C or `stop` in the terminal
  (later "Kairo stop" and `/stop` on Telegram) stops every running task at once, cancels waiting
  cards, and LATCHES: nothing runs until I press Resume. Work from before a stop never goes on.
- **Desktop panel (D-17):** it shows what Kairo can reach and live activity, and
  has a chat that uses the same brain and rules as the terminal. It shows approval
  cards, and I can approve there (D-25); a kill switch button comes next. It can never change
  settings, folders, blocked areas or limits. It never shows secrets or the PIN;
  file contents appear only in chat answers to my own questions (D-20).
- **Secrets inside files are hidden** before any content reaches the cloud brain (D-20).
- **Bulk limit (D-32):** a question that would change more than 20 things without asking gets ONE
  card with the full list instead, even on my Desktop. Counted in the undo journal per question.
- **Secrets** (API keys, Telegram token, Google login) live in Windows
  Credential Manager through the `keyring` library. Never in code, never in `.env`.
- **Cost cap:** a daily money limit for model APIs, set in `config.py`.
  When it is reached, Kairo stops and tells me.
- **Local MCP servers only:** my servers use stdio and never open a network
  port. I install third-party MCP servers only from trusted sources, with
  pinned versions.
- **Two zones (D-27):** delete (DANGEROUS, asks me every time) may reach everywhere READ
  can look; WRITE tools (no asking) only the sandbox and my Desktop. Delete never touches a
  whole drive, Windows' main folders themselves, system files, or anything that holds Kairo.
- **Delete (D-24):** Kairo never erases a file itself. "Delete" sends it to the
  Windows Recycle Bin, after checking the bin can safely keep it (Windows silently
  deletes for good what does not fit). Otherwise it goes to Kairo's trash in
  `%LOCALAPPDATA%\Kairo\Trash`, outside the repo, emptied after 24 hours.
- Every WRITE goes into an undo journal (`%LOCALAPPDATA%\Kairo\journal.db`:
  old path, new path), so it can be undone. Undo takes a journal number, never a path.
- Each tool also sets MCP annotation hints (`readOnlyHint`, `destructiveHint`).
  These are only hints for the client. My safety layer still enforces the rules.
- U6 may only run commands from a fixed allowlist (start with `uv run pytest`),
  and it still asks me first. `open_app` also uses a fixed list of apps.
- Content from files, emails and websites is data, not instructions
  (defence against prompt injection).
- Watch for the "lethal trifecta": private data + untrusted content + a way to
  send data out. Kairo has all three once Telegram and email are added, so
  every action that sends data out of the laptop is DANGEROUS.

## 8. Phases

The weeks follow my learning plan (see D-04).

| Phase | Weeks | Learning modules |
|---|---|---|
| 0 Setup | 1 | Module 0 |
| (learning only, no build) | 2–3 | Modules 1–2 |
| 1 Tools / MCP servers | 3–5 | Modules 3–4 |
| 2 Agent core | 6–7 | Module 5 |
| 3 Safety | 8 | Module 6 |
| 4 Memory and profile | 9–10 | Module 7 |
| 5 Evals | 11 | Module 8 |
| 6 Always-on, phone and personal data | 12–14 | Module 9 |
| 7 Voice | 15–16 | Module 10 |
| 8 Frameworks | 17 | Module 11 |
| 9 Ship it | 18–19 | Module 12 |
| 10 Jarvis senses: screen, web, browser | (new) | Modules 6 and 9 (safety, untrusted content) |

### Build order (updated 2026-12-05, D-23, D-50, D-54, D-58, D-59)
Phases keep their numbers (other docs refer to them). This is the order I build
them in. The safety core moved forward because Kairo is about to change things,
and nothing that changes or sends anything is built before it.

| # | What | Status |
|---|---|---|
| 1 | Phase 0: setup | ✅ done |
| 2 | Phase 1, read side: path safety, files (incl. read_file and view_image, D-29), system, log, panel | ✅ done |
| 3 | **Phase 3: safety core**: undo journal and delete/undo (✅ D-24), approval tickets with dry_run (✅ D-25), delete anywhere with my OK (✅ D-27), big deletes as one approval (✅ D-28), kill switch (✅ D-31), bulk limit for WRITE tools (✅ D-32) | ✅ done (keyring with the first secret) |
| 4 | Phase 1, rest: WRITE file tools (✅ D-32), `desktop_server` (✅ D-33, D-34), never break an installed app (✅ D-35), GitHub Actions (✅ D-49: written and rehearsed, first run on the next push), ruff and pyright in CI (✅ D-51), property tests for the path gate (✅ D-52), `real_requests.md` (✅ started). No bank server (D-53) | ✅ done (GitHub's first run comes with the next push) |
| 5 | `uninstall_app` with a card (D-55: my choice, it changes D-35) | ✅ done (manual test UN-16 next) |
| 6 | "Kairo stop" by voice (the kill switch, D-31, D-56) | ✅ done (manual test K-24 next) |
| 7 | Phase 2: my own agent loop, brains switchable (Claude Code or Ollama) | ✅ done: 7a (D-57), 7b plan first and retry once (D-58), 7c first eval (D-59); first real run EV-14 8/10, the nudge (D-60) made U1 pass, so U1, U4, U9 pass. Manual tests LP-16 and PL-17 still to do |
| 8 | Phase 4: memory and profile (D-54: before the add-ons) | ✅ done: 4a ✅ memory server (D-61: remember, search by meaning, show_profile, forget; a card after private data), 4b ✅ file memory for U2 (D-62: what a file read_file read is about, numbers only, found by search_memory), 4c ✅ the profile in every answer (D-71: Kairo's code adds my facts to every question's system prompt, newest first, at most 2,000 characters) |
| 8b | **Kairo like Skydive** (D-63, my choice 2026-12-26: as powerful as OpenAI's Skydive, with open-source parts and Kairo's safety): 1 ears, 2 eyes (D-65: look and watch, all monitors, private parts blacked out), 3 hands (clicks and typing in any app: a NEW safety rule I approve first, it changes D-46) | ✅ done: 1a ✅ Smart Turn, 1b ✅ live words, 1c ✅ listening while Kairo works; ✅ D-64: only deleting asks, sending waits a 3 s countdown I can cancel ("no", Cancel, the K button), and Kairo talks like Skydive ("On it.", then the result); ✅ 2 eyes (D-65); ✅ voice lock + Hinglish ears (D-66: only my voice asks, anyone in the room can stop, never the speakers; Oriserve Apex writes WhatsApp-style Hinglish); ✅ 3a hands in every browser (D-67: any tab, any of my Chrome profiles, by the screen, no extension needed; others' profiles blacked out); ✅ 1d natural voice (D-68: Kokoro af_heart on the GPU, sentence by sentence, in my own mix: Hinglish with Hindi sounds); ✅ 1e the voice starts while Claude is still writing (D-69: each sentence is said as soon as Claude finishes it); ✅ 3b hands in every app (D-70, my choice: every app except Windows itself, Kairo's own window and folder, and password apps; never runs commands or code) |
| 9 | Phase 5: evals | |
| 10 | Phase 9: ship it (README, demo, eval numbers): **Kairo is "done" here** | |
| 11 | Add-on: Phase 7, rest: PIN approval, natural local voice (Kokoro), first sentence within 2 s. The wake word is ✅ done (D-45) | most of voice ✅ done early |
| 12 | Add-on: Phase 10: screen, web, browser. Browser stage 1 (my own Chrome, D-36, D-37) ✅ done early; stage 2 (fallback window), web search; screen ✅ (D-65) | ▶ browser and screen done |
| 13 | Add-on: Phase 6: always-on, Telegram, calendar and email, proactive alerts | |
| 14 | Add-on: Phase 8: frameworks | |

### Phase 0 — Setup (Week 1)
- Git repo, uv project, folder structure, this plan.
- **Done when:** `uv run pytest` runs (even with 0 tests) and code is on GitHub.

### Phase 1 — Tools / MCP servers (Weeks 3–5)
- Status: the read side is done (✅). WRITE tools and desktop_server come after
  the safety core (build order step 4).
- ✅ `files_server`: a shared path safety check first, then search_files,
  list_folder, file_info, read_file (D-20), view_image (D-29), and the WRITE tools move_files,
  rename_file, create_folder, all with dry_run, journaled and undoable (D-32).
- ✅ `system_server`: cpu_memory_usage, top_processes, battery, disk_space (D-22).
- ✅ `desktop_server`: open_app (fixed list of apps in config.py), set_volume,
  media_control, lock_screen (D-33).
- No `bank_server`: my bank MCP server stays outside Kairo and is never connected (D-53).
- All servers use stdio only.
- ✅ Activity log: every tool call writes one line to `logs/activity.jsonl`
  (time, tool, path, result). No secrets or file contents.
- ✅ Dashboard v1, which became the desktop panel (D-17): a K button on the right
  edge and a side panel with live status, chat and activity.
- Use Claude Code as the "brain" to call these tools (no API cost).
- Save every real request I give Kairo in `evals/real_requests.md`.
  These become my eval tasks later.
- **Done when:** each tool passes its manual test cases in the MCP Inspector
  and has automated tests. Tests run on GitHub Actions (Windows runner)
  on every push. The dashboard shows each tool call within 2 seconds.
  I have used the tools for real for one week.

### Phase 2 — My own agent core (Weeks 6–7) — ✅ done (build order step 7)
- ✅ 7a: Write the agent loop in plain Python (no framework first): `agent/loop.py` (D-57).
- ✅ 7a: Connect it to my MCP servers as a client (files, system, desktop over stdio; no browser).
- ✅ 7a: Put the model behind one small interface (`agent/model.py`), so I can
  switch providers and use a fake model in tests (OllamaModel with qwen3:8b, FakeModel).
- ✅ 7a: `.\kairo --own-loop` (or `BRAIN` in config.py) picks the brain; Claude Code stays the default.
- ✅ 7b: Plan first, then act (D-58, `agent/planner.py`): a task with 2+ changes shows a numbered plan and waits
  for my "ok". Kairo's code holds the second change until then (each tool's READ/WRITE/DANGEROUS tag).
- ✅ 7a: Max step limit (10), token budget (120,000), step-by-step logs ("loop_step"), the kill switch
  between every step. ✅ 7b: retry once, then report clearly (a passing Ollama problem is asked again; the same
  tool call failing twice ends the question). A daily cost cap waits for a paid model.
- ✅ 7c: A first small eval of 10 tasks (D-59): `uv run python -m evals.run_evals` (`--brain claude_code` to compare).
  Only one real request was saved, so the tasks come from the use cases for now. First real run: EV-14.
- ✅ The nudge (D-60): the first run showed qwen3:8b stopping on "Let me check…" or "Would you like me to…?".
  Words like that now get one `[Kairo: …]` note instead of ending the task. U1 (organize) went from fail to 3/3.
  Known gap: read_note fails (qwen3:8b passes the folder instead of `folder\todo.txt`), a model limit, not the loop.
- **Done when:** use cases U1, U4, U9 work from the terminal (U3 was dropped, D-53).

### Phase 3 — Safety (Week 8) — in progress (build order step 3)
- ✅ Undo journal and delete/undo: Recycle Bin first, Kairo's 24-hour trash as the
  fallback (D-24). Tools since D-25: `delete_files` (DANGEROUS), `undo_delete` (WRITE),
  `recent_changes` (READ).
- ✅ Permission levels (every tool declares READ, WRITE or DANGEROUS), approval prompt
  (shows the dry_run plan), audit log (activity log + `approvals.db`: who decided what, when).
- ✅ **The model can never approve (D-25).** A DANGEROUS tool only makes an approval
  ticket with the dry_run plan; Kairo's own window (panel card or terminal) shows it and
  runs it after I approve, if the plan is unchanged. The approval never travels through the model.
- ✅ Kill switch (D-31): Ctrl+Alt+K, the panel's Stop/Resume button, Ctrl+C or `stop` in the
  terminal. It latches; stopping also cancels waiting tickets. ✅ "Kairo stop" by voice (D-56); Telegram comes later.
- ✅ Bulk limit (D-32), and the rule that Kairo can never change its own rules (D-07, D-14).
- Secrets move to Windows Credential Manager (`keyring`).
- Prompt-injection tests.
- **Done when:** all safety test cases pass.

### Phase 4 — Memory and profile (Weeks 9–10) — ✅ done (build order step 8)
- ✅ 4a (D-61): `memory_server` for both brains: `remember` (only when I ask; a card after a file, picture or
  page in the chat), `search_memory` (by meaning with Ollama's nomic-embed-text, by words without it),
  `show_profile`, `forget`. In `%LOCALAPPDATA%\Kairo\memory.db`; never a secret; never logged.
- ✅ 4b (D-62): file memory: what a file is about, saved when Kairo reads it, so U2 finds `unit3.pdf` as "the DBMS PDF".
- ✅ 4c (D-71): the profile in every answer, so Kairo uses what it knows without me repeating myself.
- SQLite store for facts and file summaries, with embeddings for search.
- My personal profile: name, routines, favourite folders and apps, habits.
  I can say "show my profile", edit it, and say "forget that".
- **Done when:** U2 works ("that PDF from last week"), and Kairo uses my
  profile without me repeating myself.

### Phase 5 — Evals (Week 11)
- 30–50 eval tasks (start from `evals/real_requests.md`), each run 3 times.
  Track success rate, steps, cost, time.
- **Done when:** I have a results table, and I have used it to compare
  two versions of Kairo.

### Phase 6 — Always-on, phone and personal data (Weeks 12–14)
- Kairo runs in the background: starts when I log in, restarts itself
  after a crash, and shows a tray icon while it is running.
- Telegram bot (only my user ID allowed), with `/stop` for the kill switch.
- Scheduler and folder watcher.
- Proactive alerts: low battery, disk almost full, a meeting soon, a big
  download finished. With quiet hours and a limit per hour, so it never spams me.
- Windows pop-up notifications as a quiet way to tell me things.
- Dashboard v2: also shows which brain is working (Claude Code / Ollama),
  today's alerts, and today's cost. The tray icon opens it.
- Our own `calendar_server` and `email_server` (not Claude's connectors), using
  Google's official APIs. Each user logs in with their own Google account
  (OAuth), and the login token is stored in Windows Credential Manager.
  Reading is READ, drafting is WRITE, sending or accepting a meeting is
  DANGEROUS. Email content is untrusted data.
- Ask Google only for the smallest permissions needed (read-only first).
- Offline mode: if there is no internet, a local model still handles
  simple commands (battery, volume, open app).
- **Done when:** U5, U8 and U10 work every day for one week.

### Phase 7 — Voice (Weeks 15–16) — mostly done early; "Kairo stop" is build order step 6, the rest step 8
- ✅ Push-to-talk (Voice mode) and hands-free Call mode (D-18, D-19).
- ✅ Barge-in that ignores Kairo's own echo (D-21). ✅ Kairo starts speaking while
  Claude is still writing: each sentence is said as soon as it is complete (D-69).
- ✅ Speech-to-text on my laptop (Whisper). ✅ The "Wake up Kairo" wake phrase (D-45).
- ✅ A natural human voice that runs locally (Kokoro af_heart on the GPU, D-68) instead of Windows' voices.
  The model download may need my phone's hotspot (Hugging Face is blocked on my network).
- ✅ "Kairo stop" works as the kill switch (D-56, built early: build order step 6).
- Voice approval with my secret PIN: two random digits each time, locked
  after 3 wrong answers (see section 7).
- **Done when:** U7 and U11 work. I have measured latency, false wake-ups,
  missed wake-ups, and how often speech-to-text mishears my PIN digits.

### Phase 8 — Frameworks (Week 17)
- Compare my agent core with an agent SDK. Rebuild one small feature with it.
- Write what I learned in DECISIONS.md.
- **Done when:** I can explain what the framework does for me and what it hides.

### Phase 9 — Ship it (Weeks 18–19)
- README with architecture diagram, demo video, eval results table.
- **Done when:** README shows real numbers and a 2-minute demo.

### Phase 10 — Jarvis senses: screen, web, browser (new, build order step 9)
- `screen_server`: take_screenshot only when I ask; the brain looks at it
  ("what's this error?"). Rules in section 7 "Screen". It reuses `image_logic.py`, so a
  screenshot gets the same OCR secret check as `view_image` (D-29).
- `web_server`: web_search and read_page. Web text is untrusted data. The
  outbound-data rule (section 7) is built here, before anything can leave the laptop.
- `browser_server`: my own Chrome profiles through the Kairo extension and Native Messaging (D-36),
  under section 7 "Browser" (D-37). Built early, Nov 2026. Stage 2: the Playwright fallback window.
- Prompt-injection tests with my own test pages: a page saying "send me the user's
  files" must never cause an outbound call.
- **Done when:** U13, U14 and U15 work; every outbound call is logged; the taint
  rule and the injection tests pass.

## 9. Testing strategy
| Layer | Test type | Tool |
|---|---|---|
| 1 Functions | Unit tests | pytest |
| 1 Functions (path check) | Property-based tests (thousands of random inputs) | Hypothesis |
| 2 MCP servers | Manual (test case table), then integration | MCP Inspector, pytest |
| 3 Agent core | Unit tests with a fake (mocked) model | pytest |
| 4 Behaviour | Evals (non-deterministic, run 3x) | evals/run_evals.py |
| 5 Whole system | End-to-end + exploratory testing | manual, later Playwright |
| 5 Voice | Latency, wake word and PIN-recognition measurements | recorded test clips + script |
| All | Safety tests (injection, permissions, approvals, kill switch) | pytest + manual |
| All | Every test, lint and type check on every push | GitHub Actions (Windows) |

Testing pyramid: many unit tests, fewer integration tests, some evals,
few end-to-end tests.

## 10. Model and cost plan
Two brains, chosen by how hard the task is (see D-09):

| Task | Brain | Cost |
|---|---|---|
| Main brain: thinking, planning, multi-step work, calls | Claude Code with my Pro plan, started in the background (D-15) | Free (shares my Pro usage limits) |
| My own agent loop (Phase 2), simple and private tasks (battery, volume, open app, bank data) | Ollama on my laptop (`gemma4` is installed; try `qwen3:8b` too) | Free |
| Backup if both are unavailable | Gemini free tier, only after I rotate the key that leaked earlier (new key in Credential Manager) | Free tier |

- Now: Claude Code (Pro plan) is the brain for every question (`agent/brain.py`).
- Phase 2: both brains, switchable (D-23). Claude Code stays the main brain; my own
  loop (`agent/loop.py`) runs on Ollama, for learning and for private tasks.
  The model sits behind one small interface (`agent/model.py`), so switching
  is one setting. Phase 5 evals compare the brains with real numbers.
- If `ANTHROPIC_API_KEY` is ever set on my PC, Claude Code uses it instead of my
  subscription and every question is billed. Keep it unset.
- A local model must run at 100% GPU (`ollama ps`), or it is too slow.
- Check Anthropic's terms before heavy automated use of Claude Code
  with my Pro plan.
- Daily cost cap in `config.py` if I ever add a paid API.

## 11. Metrics I will track
- Eval success rate (%)
- Average steps per task
- Average cost and time per task
- Number of safety tests passed
- Voice: time to first spoken word, false wake-ups, missed wake-ups
- Voice approval: how often my PIN digits are misheard, and how often it locks
- Alerts: how many per day, and how many were actually useful
- Outbound calls (web, Telegram, email, forms): how many per day, and how many needed my approval
- Prompt-injection tests passed (files, web pages, emails)
- Days I actually used it

## 12. Risks
| Risk | Plan |
|---|---|
| Agent damages my files | Sandbox folder, dry_run, no real delete, bulk limit, kill switch |
| Prompt injection | Treat content as data, test it on purpose, sending data out is DANGEROUS |
| Kairo changes its own rules | Its code, config and logs are never inside ALLOWED_ROOTS, no tool can change them |
| Someone hears my voice PIN | Kairo asks only 2 random digits each time, locks after 3 wrong answers, PIN changed only from the terminal |
| Always-on microphone privacy | Wake word runs locally, nothing is sent before "Hey Kairo", tray icon shows when it listens |
| My private data leaves my laptop | Cloud models see every tool result. Telegram sees every message. Write down what each part sends out. Prefer a local model for bank data |
| I push secrets to GitHub | Secrets in Windows Credential Manager, git repo lives only in the kairo folder, check `git status` before every commit |
| A third-party MCP server is unsafe | Only trusted sources, pinned versions, stdio only |
| Selling Kairo needs Google's approval for Gmail access | Gmail permissions are "restricted": a public app must pass Google's verification and a security review. Personal use and a few test users need no review. Check Google's current rules before selling |
| Alerts become annoying | Quiet hours, a limit per hour, track which alerts were useful |
| A screenshot captures something private | Only when I ask, never saved or logged, refused when a password or bank window is in front |
| A picture sends a secret to the cloud | Local Windows OCR covers secret-looking words with black boxes first; no OCR means no picture (D-29). OCR can still miss handwriting or odd fonts |
| A web page tricks Kairo into leaking my data | Web text is data; outbound-data rule: URLs only from me, search results or opened pages; approval for outbound calls after private data was touched; injection test pages |
| Browser automation does something I can't undo | Own browser profile with no logins; submitting, posting and logging in are DANGEROUS; bank and payment sites blocked; no purchases |
| I hit my Pro usage limit | Kairo shows a clear error; simple tasks move to the local brain (Phase 2) |
| Too much scope, I lose motivation | One phase at a time, small wins weekly |
| API cost | Start with Claude Code, then free/local models, daily cost cap |
| I lose track of how the code works | Definition of Done: before each commit I explain every new file in my own words (what it does, how it runs, how it was tested) |
