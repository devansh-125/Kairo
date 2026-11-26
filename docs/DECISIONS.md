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

### D-24: Delete = Windows Recycle Bin, with Kairo's 24-hour trash as the fallback (2026-11-26)
- **Decision:** Kairo never erases a file itself. "Delete" sends it to the Windows Recycle
  Bin, so I can restore it there like anything I delete. Kairo first checks the bin can
  SAFELY keep it: a fixed drive, the bin not set to "delete immediately" (`NukeOnDelete`),
  and the item smaller than the bin's limit (`MaxCapacity`, read from the registry). If not
  (a USB stick, a huge file), it goes to Kairo's own trash, `%LOCALAPPDATA%\Kairo\Trash`,
  and is removed for good after 24 hours (`TRASH_KEEP_HOURS` in config.py). The undo
  journal (SQLite) lives next to it, in `%LOCALAPPDATA%\Kairo\journal.db`. After recycling,
  Kairo finds the item in the bin (`$R`/`$I` files) and journals its exact place, so undo
  restores the right one even if older files with the same name are in the bin. Undo takes
  a journal number, never a path. The always-running panel empties old trash every hour.
- **Other options:** `sandbox/_trash/` inside the kairo folder (the old plan: git ignores
  it, but deleted personal files would sit inside a code project); only Kairo's own trash
  (I could not restore from the familiar Recycle Bin); the `send2trash` library (I read its
  source: it sets FOF_NOCONFIRMATION without FOF_WANTNUKEWARNING, so a file too big for the
  bin would be silently deleted for good); keeping Kairo's trash forever.
- **Why:** My choice: deleted files belong in the Recycle Bin I already know, and personal
  data must stay out of the project folder. The checks matter because Windows does not
  refuse what the bin cannot keep; it deletes it. Kairo calls Windows itself
  (SHFileOperationW) with the nuke-warning flag as a second guard.
- **Trade-off:** The 24-hour clean-up of Kairo's trash is a real permanent delete (my
  choice). Windows may also drop the oldest Recycle Bin items when the bin is full (normal
  Windows behaviour). Undo relies on Windows' `$Recycle.Bin` file format (tested with both
  versions, and with my real Recycle Bin).

### D-23: Plan update: Jarvis senses, safety core first, switchable brains (2026-11-26)
- **Decision:** Four new abilities are added to the plan: see my screen (on request),
  web search and reading, browser automation, and a natural local voice with a wake
  word (moved earlier). Screen, web and browser become a new Phase 10, and each got its
  safety rules in PROJECT_PLAN section 7 before any code: the outbound-data
  ("lethal trifecta") rule, screen rules and browser rules. The build order changed:
  the Phase 3 safety core (undo journal, `_trash`, approval tickets, kill switch, bulk
  limit) comes next, before any tool that changes or sends anything. Phase numbers
  stay the same; a build-order table in PROJECT_PLAN section 8 is the source of truth,
  and my learning modules follow that order. For Phase 2, both brains stay,
  switchable: Claude Code (Pro plan) as the main brain, my own loop on Ollama.
- **Other options:** Keep the old order (agent loop before safety); add tools first
  (desktop_server); go Ollama-only or pay for the API in my own loop.
- **Why:** "More powerful than Jarvis" means more access, and more access means more
  risk. Screen, web and browser together with my files give Kairo private data,
  untrusted content and ways to send data out: the lethal trifecta. Writing the rules
  first, and building approval and undo before any WRITE or outbound tool, keeps the
  power safe. Keeping Claude Code as the main brain keeps quality high at no extra
  cost, while my own loop on Ollama is where I learn how agent loops work.
- **Trade-off:** WRITE tools and desktop_server wait until the safety core exists.
  Screen and browser features send more of my data to the cloud brain, so the rules
  limit them to when I ask.

### D-22: system_server, Kairo's second MCP server, and one shared tool runner (2026-11-24)
- **Decision:** A new MCP server, `kairo-system` (`servers/system_server.py`), with four
  READ tools: `battery`, `cpu_memory_usage`, `top_processes` and `disk_space`. The numbers
  come from `psutil`. It is a separate server, not more tools in kairo-files, and the brain
  gets it with one new line in `SERVERS`. The "run a tool, log it, turn errors into clear
  messages" code moved from files_server into `servers/tool_runner.py`, used by both servers.
  `top_processes` returns only program names (never command lines, which can hold tokens)
  and adds up same-named processes (Chrome's 43 processes = one program).
- **Other options:** Put the tools in kairo-files (one server doing two unrelated jobs);
  call Windows commands like `tasklist` and read their text (fragile); copy `_safely` into
  each server (two copies to keep in step, and Phase 3's permission checks would need both).
- **Why:** One server per topic keeps each one small and easy to test, and is how MCP is
  meant to be used: the brain can be given any mix of servers. A shared runner means every
  tool of every server is logged the same way, and later checked the same way.
- **Trade-off:** Each question now starts two server processes (they start in parallel, so
  it adds little). Looking at all ~400 processes takes about 1 second on Windows, so
  `top_processes` takes ~1.3 s (memory) or ~2.6 s (CPU, two looks 0.5 s apart).

### D-21: Echo-aware call audio: Kairo plays its own voice and never hears itself (2026-11-24)
- **Decision:** Three changes, after a real 5-minute call where Kairo answered its own
  words and could only be interrupted by tapping the orb:
  1. **Own playback.** Windows' voice writes the sound into memory (WAV through stdout);
     Python plays it with sounddevice. So Kairo knows how loud it is every 0.1 s.
  2. **Echo-aware barge-in.** While Kairo talks, the recorder learns the echo ratio
     (mic loudness / Kairo's loudness, the median of the last 5 s). I interrupt when I am
     louder than both 2x the normal speech bar and 3x the echo expected right now
     (looking back 0.6 s, because Bluetooth delays the sound). Speech = 3 loud pieces
     among the last 5, not 3 in a row. Audio heard while Kairo talks is thrown away,
     unless I interrupted (then the 0.5 s before is kept, so my first word is not cut).
     A last safety net: a transcript that shares 60% of its word pairs with Kairo's
     last answer is ignored as echo.
  3. **One mic stream per call.** The mic opens when the call starts and closes on Mute
     or End. Voice mode still closes it after each question.
  Every call turn writes a "voice" line to the activity log with numbers only (mic
  loudness while Kairo talked, the bar it needed, echo ratio, interrupted or not).
- **Other options:** A fixed higher bar (what I had: missed quiet voices, and still kept
  the echo); real acoustic echo cancellation (an adaptive filter, or Windows' own
  communications mode; much more complex); Silero voice detection (better at
  "is this speech?", but Kairo's echo is speech too, so it does not solve echo).
- **Why:** The log showed two "questions" that were Kairo's own answers ("underscore
  PCC" is how Windows' voice reads `_PCC`). The recorder kept everything the mic heard
  while Kairo talked. Knowing exactly what Kairo plays lets the bar follow Kairo's
  real loudness: with earbuds the echo is ~0 (measured: 0.0001), so a normal voice
  interrupts; with laptop speakers the bar rises with Kairo's own voice.
- **Trade-off:** The numbers (2x, 3x, 0.6 s, 60%) are first guesses; the "voice" log lines
  are there to tune them with real data. On laptop speakers you still need to speak up
  to interrupt. Kairo starts speaking ~0.7 s after the answer arrives (Windows makes the
  whole sound first).

### D-20: read_file: Kairo can read what is inside files, with secrets hidden (2026-11-24)
- **Decision:** A fourth READ tool, `read_file`, reads text and code files, PDFs (with
  `pypdf`) and Word .docx files (unzipped and read directly, no extra library). It
  returns one part of at most 20,000 characters with line numbers, and `next_start_line`
  for the next part. Files over 20 MB, binary files and scanned PDFs get clear messages.
  Before any content leaves the laptop, `hide_secrets()` replaces API keys, private keys,
  tokens and `password = ...` values with "[secret hidden by Kairo]". Each result says
  the content is DATA, not instructions. The log records only which lines were read.
  Secret file names were widened too (`secrets.toml`, `token.json`, `client_secret*`,
  `.ppk`, `.keystore`...).
- **Other options:** Only names and sizes (what I had: Kairo could not answer "what is in
  this file?"); send whole files (huge files would flood the brain); python-docx for
  Word (needs lxml; the XML is simple enough to read with the standard library).
- **Why:** An assistant that finds a file but cannot open it is half an assistant. The
  brain runs in the cloud, so reading content means content leaves the laptop: blocked
  areas stop secret FILES, and `hide_secrets()` stops secrets pasted inside ordinary
  files. A planted "ignore your instructions" line was tested: Kairo did not obey it.
- **Trade-off:** Pattern matching can miss an unusual secret, and sometimes hides a
  harmless value (like `password: str` in code). Excel, PowerPoint, old .doc files and
  pictures cannot be read yet.

### D-19: Call mode, like a phone call with Kairo (2026-11-24)
- **Decision:** "Talk" became "Call": a call screen with an animated orb (it grows
  with my voice while listening, dots circle it while thinking, ripples while
  speaking), live captions, a call timer, round Mute and End buttons. The call
  keeps listening until I say "bye" or press End. While Kairo speaks, the mic
  keeps listening with a higher bar, so I can interrupt by talking (or by tapping
  the orb). Calls use a "spoken style" for the brain (1 to 3 short sentences, no
  lists or paths). If an answer takes over 3 seconds, Kairo says "One moment".
  Voice is Zira (Windows); Indian English voices (Heera, Ravi) are one line away.
- **Other options:** Keep Talk mode as chat bubbles; a faster Claude model for
  calls (measured: Opus 10.1 s, Sonnet 8.8 s, Haiku 8.0 s but less accurate, so
  not worth it); streaming the answer to speak the first sentence early (later).
- **Why:** I want talking to Kairo to feel like a call, not like typing with
  extra steps. Measuring showed the slow part is the brain (about 10 s), not
  Whisper (about 1 to 3 s on the CPU), so the fix is to make waiting feel natural.
- **Trade-off:** Interrupting by voice works best with earbuds; with laptop
  speakers Kairo's own voice can reach the mic, so the bar to interrupt is higher.
  Windows' voices sound robotic; a local neural voice (Piper or Kokoro) can come later.

### D-18: Voice and Talk modes with local Whisper, built early (2026-11-24)
- **Decision:** The panel has three modes: Chat (type), Voice (speak a question,
  read the answer) and Talk (hands-free: Kairo listens, answers out loud, and
  listens again until I say "stop" or "bye"). Speech to text is OpenAI's Whisper
  ("small.en") running on my laptop with faster-whisper (GPU if available, else
  CPU). Speaking uses Windows' built-in voice in a separate PowerShell process,
  with the text sent through stdin. Audio is only kept in memory, never saved.
  This moves part of Phase 7 forward; the voice PIN approval (D-06) still comes
  with the first DANGEROUS tools.
- **Other options:** Windows' built-in speech recognition (no download, less
  accurate); a cloud speech API (accurate, but my voice leaves the laptop and it
  costs money); pyttsx3 for speaking (cannot be stopped cleanly mid-sentence).
- **Why:** Private, free, offline after one download, and accurate with my
  accent. Safe to build now because Kairo only has READ tools: nothing spoken can
  change or delete anything yet.
- **Trade-off:** A one-time model download (~480 MB) that my usual network
  blocks (Hugging Face connections are reset), so I download it once on another
  network. The model never downloads silently from inside the app.
  Windows' voice sounds robotic; a better local voice (like Piper) can come later.

### D-17: Kairo on the desktop: a fixed button, a side panel, and chat (2026-11-24)
- **Decision:** A round "K" button always sits on the right edge of my screen
  (always on top, starts with Windows from the Startup folder). Clicking it opens
  a side panel with the live status, what Kairo can reach, a Chat tab and an
  Activity tab. The chat uses the same brain as the terminal, so it has the
  same tools and the same safety rules. Only one copy runs (a Windows mutex).
  This extends D-12: the dashboard is no longer only a viewer, but it still can
  never change settings, folders, blocked areas or limits, and (for now) it
  cannot approve DANGEROUS actions.
- **Other options:** Keep the read-only window plus the terminal for chat;
  a web page (needs a network port, forbidden); a Windows tray icon only.
- **Why:** I want Kairo always one click away, like an assistant on my desktop,
  and to see what it is doing while I talk to it. tkinter comes with Python,
  so no new package and no port.
- **Trade-off:** The chat panel shows plain text only (no tables or bold), so the
  brain is told to answer in plain text. A small extra process runs all the time.
  Approving DANGEROUS actions from the panel is decided later (Phase 3).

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
