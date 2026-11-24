# Design Decisions

One entry per important choice: what I chose, the other options, why, and the trade-off.

## Template
### D-XX: <title> (date)
- **Decision:**
- **Other options:**
- **Why:**
- **Trade-off (what I gave up):**

---

### D-01: Build MCP servers before my own agent loop (2026-11-19)
- **Decision:** Phase 1 builds tools only, with Claude Code as the brain.
- **Other options:** Build the agent loop first; use a framework from day one.
- **Why:** Tools are useful on their own, cost nothing to run with Claude Code,
  and let me learn MCP and testing before the harder agent logic.
- **Trade-off:** I do not learn the agent loop until Phase 2.

### D-02: Sandbox folder and no real delete (2026-11-19)
- **Decision:** Tools only touch `sandbox/` during development. "Delete" moves to `_trash/`.
- **Other options:** Full access with confirmations only.
- **Why:** An agent with file access can cause real damage. Mistakes must be undoable.
- **Trade-off:** Less useful at first, until I widen ALLOWED_ROOTS carefully.

### D-03: Flat folder layout from the plan (2026-11-20)
- **Decision:** Code lives in root folders (`servers/`, `agent/`, `config.py`),
  as in PROJECT_PLAN.md. pytest finds them through `pythonpath = ["."]`
  in pyproject.toml.
- **Other options:** The `src/kairo/` package layout that `uv init` created.
- **Why:** It matches the plan and the commands in CLAUDE.md, and it has fewer
  folders while I am learning.
- **Trade-off:** Kairo is not an installable package yet. I may move to a
  `src/` layout in Phase 9, when I learn packaging.

### D-04: Phase order follows the learning path (2026-11-20)
- **Decision:** The phases in PROJECT_PLAN.md now use the same weeks as
  my learning plan. Evals (Phase 5) come before Telegram (Phase 6).
  Voice, frameworks and shipping got their own phases.
- **Other options:** Keep the old order, with evals at the very end.
- **Why:** The two files disagreed. Measuring the agent core before adding
  more ways to use it shows me if a new feature makes Kairo worse.
- **Trade-off:** The fun phone part (Telegram) comes a little later.

### D-05: Missing destination folder gives an error (2026-11-20)
- **Decision:** `move_file` to a folder that does not exist returns a clear
  error. Passing `create_folders=True` creates the folder first.
- **Other options:** Always create the missing folder.
- **Why:** A typo like `sandbox/Dcos/` would silently create a wrong folder,
  and the file would seem "lost".
- **Trade-off:** One extra argument when I really want a new folder.

### D-06: Voice approval with a secret PIN (2026-11-20)
- **Decision:** Voice can approve a DANGEROUS action when I say two random
  digits of my secret PIN. Kairo locks voice approval after 3 wrong answers.
  The PIN is stored only as a hash in Windows Credential Manager.
- **Other options:** Voice never approves (only terminal or Telegram);
  speaker verification (Kairo recognises my voice); saying the full PIN.
- **Why:** I want Kairo to work hands-free, like Jarvis. A PIN is simple to
  build and test. Asking random digits means someone who overhears one
  approval, or records it, cannot reuse it.
- **Trade-off:** Anyone who learns my full PIN can approve by voice.
  Speaker verification can be added later as a second check.

### D-07: Kairo can never change its own rules (2026-11-20)
- **Decision:** Kairo's code, `config.py`, safety rules, logs and undo journal
  are never inside `ALLOWED_ROOTS`. No tool can change roots, permission
  levels or limits. Only I can, by editing the files myself.
- **Other options:** Let Kairo update its own settings when I ask.
- **Why:** If a hidden instruction in a file or email could widen Kairo's
  access, every other safety rule would be useless.
- **Trade-off:** I must change settings by hand.

### D-08: Secrets in Windows Credential Manager (2026-11-20)
- **Decision:** API keys and tokens are stored with the `keyring` library in
  Windows Credential Manager. `.env` holds only non-secret settings.
- **Other options:** Keep secrets in a `.env` file.
- **Why:** A `.env` file is plain text. One wrong commit or one file-reading
  tool could leak it.
- **Trade-off:** A little more setup on a new laptop.

### D-09: Two brains: Claude Code for thinking, Ollama for simple tasks (2026-11-21)
- **Decision:** Hard thinking and planning go to Claude Code with my Pro plan,
  at my desk or started in the background. Simple, fast and private tasks go
  to a local model in Ollama (`qwen3:8b`). Gemini's free tier is the backup.
- **Other options:** Claude API for everything (best tool calling, but paid
  per token); only Ollama (free and private, but weaker and slower);
  only Gemini (free tier, but my data goes to Google).
- **Why:** No extra cost, strong thinking where it matters, and private data
  (like bank data) stays on my laptop. My old 9.6 GB model did not fit my
  8 GB GPU and was slow, so I chose a 5.2 GB model that runs fully on the GPU.
- **Trade-off:** When Claude Code runs the loop, my own code does not, so I
  still build my own loop with Ollama to learn it. Claude Code shares my Pro
  usage limits.

### D-10: A small set of general tools, built in safety order (2026-11-22)
- **Decision:** Kairo gets a fixed list of general tools (see `docs/TOOLS.md`).
  The first version has 14 tools, all READ or WRITE. DANGEROUS tools wait for
  Phase 3. I build my own files, system, desktop and bank tools, and borrow
  only trusted ready-made MCP servers (Context7, Fetch, Playwright, GitHub,
  Anthropic's connectors).
- **Other options:** One tool per task; a "run any command" tool from day one;
  using the official filesystem server instead of my own.
- **Why:** A few general tools let the model handle many requests without new
  code. Building READ, then WRITE, then DANGEROUS means no risky tool exists
  before the approval and undo system does. Building my own file tools teaches
  me Windows path safety.
- **Trade-off:** Kairo can do less at first. Tasks like deleting or running
  commands wait until Phase 3.

### D-11: Our own Gmail and Calendar servers, ready for a product (2026-11-22)
- **Decision:** Kairo uses its own `email_server` and `calendar_server`, built on
  Google's official APIs. Each user logs in with their own Google account
  (OAuth). Claude's Gmail/Calendar connectors are only a temporary help at my
  desk and never a dependency of Kairo.
- **Other options:** Rely on Claude's connectors (works only inside Anthropic's
  apps with my personal account); use an unknown community Gmail MCP server.
- **Why:** If I ever sell Kairo, a customer with only an API key would have no
  connectors. Owning these servers means Kairo runs anywhere, and each user's
  email data stays between their laptop and Google.
- **Trade-off:** More work in Phase 6 (OAuth login, token storage, Google API
  setup). A public product that reads Gmail must pass Google's verification
  and security review.

### D-12: A live dashboard as a desktop window, fed by an activity log (2026-11-22)
- **Decision:** Every tool call writes one line to `logs/activity.jsonl`.
  A small desktop window (`interfaces/dashboard.py`, built with Python's
  `tkinter`) reads that file every second and shows the allowed folders and
  what Kairo is doing right now. It is read-only, except a kill switch button
  in Phase 3. Version 1 comes in Phase 1, not Phase 6.
- **Other options:** A web page on a local server (needs an open network port,
  which my rules forbid); only the tray icon (too little information);
  waiting until Phase 6.
- **Why:** I want to see in real time which folders Kairo can touch and what it
  is doing, from the very first tool. A log file is simple and decouples the
  dashboard from the tools: tools only write, the dashboard only reads.
  `tkinter` comes with Python, so no new package and no port.
- **Trade-off:** `tkinter` looks plain. Checking the file every second is a
  tiny delay, not true instant updates. Fine for a personal tool.

### D-13: Relative paths start inside the first allowed folder (2026-11-22)
- **Decision:** When a tool gets a path without a drive letter, like
  `Downloads/notes.pdf`, `check_path` treats it as inside the first allowed
  folder (the sandbox). Absolute paths are used as they are, then checked.
- **Other options:** Treat it as relative to the folder Kairo was started from.
- **Why:** The same request must always touch the same file, wherever Kairo is
  started. The model also never needs to know my full folder path.
- **Trade-off:** When I add a second allowed folder (like Downloads), the model
  must use a full path to reach it.

### D-14: Kairo's own folder is a protected zone that wins over ALLOWED_ROOTS (2026-11-23)
- **Decision:** `check_path` always refuses any path inside the kairo folder
  (code, `config.py`, logs, `.git`), except the `sandbox/` folder. This rule is
  hard-coded in `servers/path_safety.py`, not in `config.py`.
- **Other options:** Trust that I never put a big parent folder (like Desktop)
  in `ALLOWED_ROOTS`; keep a list of protected files; refuse to start Kairo if
  an allowed folder contains the kairo folder.
- **Why:** Kairo lives on my Desktop. If I allowed the whole Desktop, the
  allow-list alone would let Kairo edit its own rules. The config test only
  catches that when I run pytest. Blocking the whole folder (not a file list)
  also protects folders we add later, like `agent/`. Refusing to start would
  stop me from allowing the Desktop at all, which I may want.
- **Trade-off:** Kairo can never work on its own code, even when I want it to.
  I do that myself with Claude Code.

### D-15: Kairo has its own front door; Claude runs locked down in the background (2026-11-23)
- **Decision:** I talk to Kairo through its own interface (`kairo` in the terminal,
  later Telegram and voice), never through the Claude Code chat. Kairo's brain
  (`agent/brain.py`) starts Claude Code in the background with `claude -p`, and
  locks it down: no built-in tools (`--tools ""`), only Kairo's MCP servers
  (`--strict-mcp-config`), everything else denied (`--permission-mode dontAsk`),
  my Claude Code settings ignored, and started from a folder outside kairo.
- **Other options:** Use the Claude Code chat as Kairo's interface; the Claude API
  (needs a paid key); `--bare` mode (also needs a paid API key, not my Pro plan).
- **Why:** Kairo should be its own assistant, not a chat window. With Claude Code's
  own Edit, Write and Bash switched off, every file action must go through my
  MCP tools and `check_path`. This closes the gap where Claude Code's own tools
  skipped my safety gate. It uses my Pro plan, so it costs nothing extra.
- **Trade-off:** Each question starts Claude Code, which takes a few seconds,
  and it uses my Pro usage limits. If I sell Kairo, this part becomes the
  Claude API, but the MCP servers stay the same.

### D-16: Whole PC for READ, minus hard-coded blocked areas (2026-11-24)
- **Decision:** READ tools may look anywhere on C:\ and D:\. Instead of a list of
  allowed folders, `path_safety.py` has hard-coded blocked areas:
  Kairo itself (D-14); secrets (`.ssh`, `.aws`, `.env`, `*.pem`, every hidden
  `.` item at the top of my home folder, AppData except `AppData\Local\Temp`);
  Windows system (`Windows`, `Program Files`, `ProgramData`, `$Recycle.Bin`,
  `NTUSER.DAT`); and other users' folders. I can add my own private folders
  to `EXTRA_BLOCKED` in config.py. WRITE tools stay limited to `WRITE_ROOTS`
  (only the sandbox) until the undo journal and activity log exist.
  This replaces the sandbox-only part of D-02 for READ.
- **Other options:** Keep the allow-list (I must add each folder by hand);
  only my user folder; whole PC with no blocked areas.
- **Why:** An agent should find my files wherever they are, without me listing
  folders first. A deny-list keeps the dangerous places out: secrets that could
  leak once Telegram exists, Windows files that could break the laptop, and
  Kairo's own rules. Blocked areas live in code, not config, so a config edit
  can never unblock them. Lists and searches hide blocked items completely.
  A list of secret names always misses some (my first version missed `.kaggle`,
  `.codex` and `.gemini`), so every hidden item at the top of my home folder
  is blocked as a rule.
- **Trade-off:** More reach means more risk if a check has a bug, so the
  path-safety tests matter even more. Searching a whole drive is slow, so a
  search stops after 20 seconds and skips `node_modules`, `.git` and `.venv`.
  Kairo cannot read tool settings in my home folder, even when I want it to.
