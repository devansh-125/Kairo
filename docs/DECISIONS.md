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
