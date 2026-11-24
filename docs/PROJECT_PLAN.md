# Kairo — Project Plan

## 1. Vision
Kairo is a personal AI agent that lives on my laptop, like my own Jarvis.
I wake it with "Hey Kairo", or talk to it from the terminal or Telegram,
and it does real tasks on my computer: organizing files, finding documents,
opening apps, tracking expenses, checking my calendar and email, checking
system health, and sending me daily summaries. It also speaks up on its own
when something needs my attention. It knows my habits, and I can approve actions by voice with my secret PIN.
A small dashboard on my desktop shows, live, which folders Kairo can access
and what it is doing right now.
It is safe by design: it asks before risky actions, and it can never
change its own safety rules.

## 2. Goals
- **Learning:** understand every layer of an agentic system by building it.
- **Testing:** practise every type of testing on a real system.
- **Interviews:** have a deep project I can explain layer by layer.
- **Daily use:** I should actually use it every day.

## 3. Non-goals (not now)
- Not a product for other users yet. But no part of Kairo may depend on my
  personal accounts or on Claude's built-in connectors, so it could become
  a product later (see D-11).
- No fine-tuning models.
- No fancy UI. Terminal, Telegram, voice, a tray icon and notifications are enough.
- No access to bank websites, passwords, or payments.

## 4. Example use cases
| # | Request | Tools used |
|---|---|---|
| U1 | "Organize my Downloads folder by file type" | files |
| U2 | "Find the PDF about DBMS I downloaded last week" | files, memory |
| U3 | "How much did I spend on food in October?" | bank |
| U4 | "My laptop is slow. Why?" | system |
| U5 | "Every morning at 8, send me a summary on Telegram" | scheduler, telegram, calendar, email |
| U6 | "Run my project's tests and tell me what failed" | system |
| U7 | "Hey Kairo, how much battery is left?" | voice, system |
| U8 | (Kairo speaks first) "Battery is at 15%. Plug in your charger." | alerts, system |
| U9 | "Open VS Code and play my music" | desktop |
| U10 | "What does my day look like?" | calendar, email, profile |
| U11 | "Hey Kairo, delete old screenshots" → I approve with my voice | voice, files, safety |
| U12 | (I glance at the dashboard) Which folders can Kairo touch, and what is it doing right now? | dashboard, activity log |

## 5. Architecture (5 layers)
```
Layer 5  Interfaces      terminal, Telegram bot, voice, dashboard, tray icon, notifications
Layer 4  Behaviour       (measured by evals)
Layer 3  Agent core      loop, planner, memory, profile, alerts, safety, logs
Layer 2  MCP servers     files, system, desktop, bank, calendar, email (later: browser)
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
├── CLAUDE.md
├── README.md
├── pyproject.toml
├── config.py              # ALLOWED_ROOTS, limits and settings (Kairo can never edit it)
├── .env                   # non-secret settings, never committed
├── servers/               # Layer 2: MCP servers (stdio only, no network port)
│   ├── files_server.py
│   ├── system_server.py
│   ├── desktop_server.py  # open apps, volume, media, lock screen
│   ├── bank_server.py
│   ├── calendar_server.py # (from Phase 6)
│   └── email_server.py    # (from Phase 6)
├── agent/                 # Layer 3 (from Phase 2)
│   ├── loop.py
│   ├── planner.py         # plan first, then act
│   ├── model.py           # one small interface for the model (real, fake or local)
│   ├── safety.py
│   ├── killswitch.py      # stops everything at once
│   ├── memory.py
│   ├── profile.py         # my personal profile (from Phase 4)
│   ├── alerts.py          # proactive alerts (from Phase 6)
│   └── logger.py
├── interfaces/            # Layer 5 (from Phase 6)
│   ├── telegram_bot.py
│   ├── notifications.py   # Windows pop-up notifications
│   ├── dashboard.py       # desktop window: allowed folders + live activity (from Phase 1)
│   ├── tray.py            # tray icon, shows Kairo is running
│   └── voice.py           # (Phase 7) wake word, speech, voice approval
├── evals/                 # Layer 4
│   ├── real_requests.md   # real requests I give Kairo (from Phase 1)
│   ├── tasks.yaml         # (from Phase 5)
│   └── run_evals.py
├── tests/
│   ├── unit/
│   └── integration/
├── sandbox/               # the ONLY folder tools may touch during dev
├── logs/                  # activity log the dashboard reads (never committed)
└── docs/
    ├── PROJECT_PLAN.md
    ├── LEARNING_PATH.md
    ├── TEST_CASES.md
    ├── DECISIONS.md
    └── DEVLOG.md
```

## 7. Safety model
| Level | Examples | Rule |
|---|---|---|
| READ | search_files, list_folder, cpu_usage, read_calendar, read_email | Allowed |
| WRITE | move_file, rename_file, create_folder, open_app, set_volume, lock_screen, draft_email | Allowed, logged, dry_run available |
| DANGEROUS | delete, send email/message, accept a meeting, kill process, run a command | Always ask me first, and show the dry_run result |

### Who can approve
- Me in the terminal.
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
  rules, the logs and the undo journal are never inside `ALLOWED_ROOTS`.
  The path check refuses them even if I widen `ALLOWED_ROOTS` later.
  No tool can change `ALLOWED_ROOTS`, permission levels or limits.
  Only I can, by editing the files myself.
- **Kill switch:** a hotkey, the words "Kairo stop", or `/stop` on Telegram
  stops every running task at once.
- **Dashboard is read-only:** it shows `ALLOWED_ROOTS` and live activity, but it
  can never change them. Its only action button is the kill switch (Phase 3).
  It never shows secrets, the PIN, or file contents.
- **Bulk limit:** a task that would change more than 20 files needs my
  approval, with the full list, even if each change is only WRITE.
- **Secrets** (API keys, Telegram token, Google login) live in Windows
  Credential Manager through the `keyring` library. Never in code, never in `.env`.
- **Cost cap:** a daily money limit for model APIs, set in `config.py`.
  When it is reached, Kairo stops and tells me.
- **Local MCP servers only:** my servers use stdio and never open a network
  port. I install third-party MCP servers only from trusted sources, with
  pinned versions.
- "Delete" moves files to `_trash/`. Nothing is permanently deleted.
  Files in `_trash/` remember their original path, so they can be restored.
- Every WRITE goes into an undo journal (old path, new path), so the last
  action can be undone.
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

The weeks match LEARNING_PATH.md (see D-04).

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

### Phase 0 — Setup (Week 1)
- Git repo, uv project, folder structure, this plan, CLAUDE.md.
- **Done when:** `uv run pytest` runs (even with 0 tests) and code is on GitHub.

### Phase 1 — Tools / MCP servers (Weeks 3–5)
- `files_server`: a shared path safety check first, then search_files,
  list_folder, move_file (dry_run), file_info.
- `system_server`: cpu_memory_usage, top_processes, battery, disk_space.
- `desktop_server`: open_app (fixed list of apps), set_volume,
  media_play_pause, lock_screen.
- `bank_server`: clean up my existing server, add tests.
- All servers use stdio only.
- Activity log: every tool call writes one line to `logs/activity.jsonl`
  (time, tool, path, result). No secrets or file contents.
- Dashboard v1 (`interfaces/dashboard.py`): a small desktop window that shows
  the allowed folders and the last tool calls, refreshed every second.
- Use Claude Code as the "brain" to call these tools (no API cost).
- Save every real request I give Kairo in `evals/real_requests.md`.
  These become my eval tasks later.
- **Done when:** each tool passes its manual test cases in the MCP Inspector
  and has automated tests. Tests run on GitHub Actions (Windows runner)
  on every push. The dashboard shows each tool call within 2 seconds.
  I have used the tools for real for one week.

### Phase 2 — My own agent core (Weeks 6–7)
- Write the agent loop in plain Python (no framework first).
- Connect it to my MCP servers as a client.
- Put the model behind one small interface (`agent/model.py`), so I can
  switch providers and use a fake model in tests.
- Plan first, then act: for a big task, show a numbered plan and wait for my "ok".
- Max step limit, token budget, daily cost cap, retry on tool failure,
  step-by-step logs.
- Run 10 requests from `evals/real_requests.md` as a first small eval.
- **Done when:** use cases U1, U3, U4, U9 work from the terminal.

### Phase 3 — Safety (Week 8)
- Permission levels, approval prompt (shows the dry_run result), audit log,
  `_trash/`, undo journal.
- Kill switch (hotkey first; voice and Telegram come in later phases).
  The dashboard gets a kill switch button and shows pending approvals.
- Bulk limit, and the rule that Kairo can never change its own rules.
- Secrets move to Windows Credential Manager (`keyring`).
- Prompt-injection tests.
- **Done when:** all safety test cases pass.

### Phase 4 — Memory and profile (Weeks 9–10)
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

### Phase 7 — Voice (Weeks 15–16)
- Push-to-talk first, then the "Hey Kairo" wake word with voice activity
  detection.
- Natural talk: Kairo starts speaking within 2 seconds, streams its answer,
  and stops talking when I interrupt (barge-in).
- Wake word and speech-to-text run on my laptop where possible.
- "Kairo stop" works as the kill switch.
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
| Thinking, planning, hard multi-step work | Claude Code with my Pro plan, at my desk or started in the background | Free (Pro plan limits) |
| Simple, fast, private tasks (battery, volume, open app, bank data) | Ollama on my laptop, `qwen3:8b` (5.2 GB, fits my 8 GB GPU) | Free |
| Backup if both are unavailable | Gemini free tier (key in Credential Manager) | Free tier |

- Phase 1: Claude Code (Pro plan) is the brain for my MCP tools.
- Module 1–2 practice and Phase 2 onward: my own loop uses Ollama.
- The model sits behind one small interface (`agent/model.py`), so switching
  is one setting. Phase 5 evals compare the brains with real numbers.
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
| Too much scope, I lose motivation | One phase at a time, small wins weekly |
| API cost | Start with Claude Code, then free/local models, daily cost cap |
| I copy code without understanding | Explain → Approve → Build → Explain rules in CLAUDE.md, 2 check questions per file, I explain each file before I commit |

## 13. Interview story outline
1. Problem and goal (1 sentence)
2. The 5 layers, top to bottom
3. One hard design decision (from DECISIONS.md)
4. How I tested each layer, bottom to top
5. One real failure and how I fixed it (from DEVLOG.md)
6. Results (eval numbers)
7. What I would do next
