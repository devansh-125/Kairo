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
