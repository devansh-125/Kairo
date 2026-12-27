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

### D-71: The profile in every answer: Kairo's code adds my facts to the system prompt (2026-12-27)
- **Problem:** Kairo had my facts (D-61), but the AI had to think of calling `search_memory` first. Often it did
  not, and asked me again ("Which folder are your notes in?"). Phase 4's goal is "Kairo uses my profile without me
  repeating myself".
- **Decision:**
  - **Kairo's code, never the AI, adds the facts** to the system prompt of every question, in both brains
    (`memory.profile_note()`, `brain.profile_for()`). Claude Code gets them with `--append-system-prompt` (next to
    the spoken style in a call); the own loop puts them in its system message, rebuilt for every question.
  - **Only facts, newest first, at most `PROFILE_CHARS` (2,000) characters** (about 500 tokens). Older facts: the
    note says how many and that `search_memory` finds them. Files Kairo read (D-62) are never in it: their paths
    are private, and there can be hundreds.
  - **Facts, never instructions:** the note says so, and each fact is one line (a fact cannot fake a new rule).
    D-64 lets the AI save a fact at once, even after reading a page, so a poisoned fact is possible; this keeps it
    from becoming an order in every later chat. I can see and forget every fact.
  - **Never in the question text** (which the activity log keeps): the system prompt is not logged.
  - **Same rules as reading memory:** a question that got facts is marked private (D-37), and a memory problem
    never stops a question (then no facts).
  - **Fresh enough:** Claude Code keeps a chat's first system prompt, so a chat keeps the profile it started with;
    what I say in that chat (remember, forget) it knows anyway. A new chat, a call, and every own-loop question get
    the current facts.
- **Other options:** Leave it to the AI to call `search_memory` (it often forgets); add only the facts that match
  the question by meaning (needs Ollama for every question, and a small model's scores are close together, so a
  needed fact can be missed); put the facts in the question text (logged, and repeated in the chat's history);
  ChatGPT-style automatic memory (Kairo saving facts by itself: against D-61).
- **Why:** This is how ChatGPT's and Claude's own saved memories work: a short list in every conversation. My
  facts are few and short, so all of them fit, and it needs no extra model call.
- **Measured:** a real Claude Code question "Where do I keep my college notes?" with one saved fact: the answer named
  the folder, with no tool call, and the activity log did not hold the fact.
- **Trade-off:** My facts go to Claude with every question, also when they do not matter (they are things I asked
  Kairo to remember; the own loop keeps them on the laptop). About 500 tokens more per question at most. Past
  2,000 characters, only the newest facts are always there.

### D-70: Kairo's hands in every app, except Windows itself, Kairo and password apps (2026-12-27)
- **Problem:** The hands (D-67) worked only in browsers. Spotify, WhatsApp, VS Code, Word and every other app kept
  D-46: Kairo could bring them to the front and type at the cursor, but never click or press a key there.
- **Decision (my choices):**
  - **Which apps (my choice: "All, minus only Kairo and password apps"):** `click_on_screen`, `press_keys` and
    `scroll_screen` work in every app and every browser window. Terminals and admin tools are allowed too.
  - **Risky Windows parts (my choice: "None of these"):** never File Explorer, the desktop, the taskbar, the Start
    menu, Windows search, the shell's pop-ups, Control Panel, Settings and Windows Security
    (`WINDOWS_ITSELF` in `servers/hands_logic.py`). For those Kairo uses its file tools, `open_app` and
    `switch_window`, and tells me what to change in Settings.
  - **Kept from CLAUDE.md (never-break rules, not part of the choice):**
    - Kairo's own window, and any app window whose title shows Kairo's folder (a code editor on kairo), are
      refused: Kairo never changes itself (D-14). A browser page about "kairo" is fine (the title check is only
      for apps, not web pages).
    - "Run a command" is DANGEROUS, and there is no card that can show a command exactly. So in a terminal
      (Windows Terminal, PowerShell, cmd, Git Bash, and the terminal panel inside VS Code) Enter, paste and
      right-click (which pastes) are refused. In a code editor, F5 and Ctrl/Shift/Alt+Enter are refused, and in
      any app a button named Run, Debug or Execute is refused. Kairo cannot type a command either: `type_text`
      (D-47) still refuses terminals, and `press_keys` never types letters.
    - Never: uninstall, End task / End process, Reset this PC, factory reset, format a disk (`NEVER_WORDS`), on top
      of D-67's never-list (buying, deleting by Kairo's hand, password apps, someone else's profile, bank and
      password sites). Developer tools keys are refused in every app (Electron apps have them too).
    - The countdown (D-64) works the same in apps: Send, Post, Submit, Log in, Save, and Enter on a chat box.
  - **Same seven checks for every action:** a mark from the latest look (never from before a Stop), the thing
    there is still what Kairo saw, not covered (`screen_rules.why_covered`), not one of the never-places, the app in
    front, the kill switch right before, then one real click or key.
- **Other options:** Keep D-46 (no clicks in apps); allow everything including Explorer and Settings (Explorer has
  Delete and Rename buttons that would skip the delete card and the undo journal; Settings can turn off security);
  allow terminals with a card per command (a click on a terminal's text cannot show the full command, so the card
  would not show exactly what runs).
- **Why:** Skydive-style help needs hands where I work (Spotify, WhatsApp desktop, VS Code). Windows' own parts
  already have safer Kairo tools (move, rename and delete go through the journal and the card), and the
  run-code rule keeps the one DANGEROUS action without a card away from the hands.
- **Changes:** D-46 (other apps were show-and-type only) and D-67 ("still browsers only") are replaced by this.
- **Known gaps:** Notepad editing a Kairo file is not caught (its title does not show the folder); a REPL inside an
  app that is not a terminal (IDLE) gets only the countdown on Enter; the main VS Code window on kairo is fully
  off-limits to the hands, even for harmless clicks; "Save" clicks in apps wait the countdown.

### D-69: The voice starts while Claude is still writing (2026-12-27)
- **Problem:** With Kokoro (D-68), Kairo spoke sentence by sentence, but only after Claude's WHOLE answer was in.
  For a 3-sentence answer I waited about one extra second of silence after Claude had already written the first
  sentence.
- **Decision:**
  - **Claude Code's partial messages:** the brain adds `--include-partial-messages`, so Claude Code sends each
    piece of text as it is written (`stream_event` lines with `text_delta`), next to the usual whole messages.
  - **`agent/answer_stream.py` decides what to say (plain logic, no sound):** it cuts the text into sentences.
    Before the first tool, each sentence is said as soon as it is complete ("On it."). After a tool, the first
    sentence is held: if a second sentence follows in the same block, it is the answer and everything streams from
    then on; if the block has one sentence and another tool follows, it was narration ("Let me check the disk.")
    and is dropped (D-64: only the first words and the result are said). Thinking and sub-agent text are ignored.
  - **The speaker plays an `Utterance`:** a queue of sentences that grows while it plays, as ONE item in the
    speaker's queue, so Stop, "no" and the echo check work as before. The next sentence is made while one plays.
  - **The same limits:** the 600-character cap ends with "The rest is on your screen."; hanging up or Stop says
    nothing more. The words said while Claude wrote are Kairo's own words for the echo check (D-21), and the
    answer is never said twice (`Reply.spoken`).
- **Other options:** Wait for the whole answer (D-68, simple, a second slower); stream every sentence including
  narration (talks too much, against D-64); ask Claude for a separate short "spoken" answer first (a second
  request, slower and costs usage).
- **Why:** A real run on this laptop: the first answer sentence was said at 5.72 s, the whole reply was in at
  6.67 s. Kairo now talks about a second earlier on a short answer, more on a long one.
- **Trade-off:** A held first sentence after a tool waits for the second sentence, so a one-sentence answer is
  said at the end, as before. The sentence cutter can split at "e.g. " or "Mr. " (a short pause, no lost words).

### D-68: A natural voice: Kokoro on the laptop, sentence by sentence, in my own mix of Hindi and English (2026-12-26)
- **Problem:** Kairo spoke with Windows' Zira voice: robotic, made for the WHOLE answer in a PowerShell process
  before the first sound, and unable to say Hindi ("khol diya" was read as English letters).
- **Decision (my choices):**
  - **The voice:** Kokoro-82M v1.0 (an open model, Apache 2.0), the American woman voice `af_heart` (my choice,
    `VOICE` in config.py; "windows" = the old voice). It runs through sherpa-onnx, which Kairo already has (the
    voice lock uses it): no PyTorch, nothing leaves the laptop. The full model (325 MB): the smaller int8 one was
    slower than real time on this CPU.
  - **On the NVIDIA GPU (D-43's plan), the CPU only as a fallback:** measured on this laptop next to Whisper, the
    CPU swung from 2.8x faster to 3x SLOWER than real time (the CPU and memory are shared with VS Code, Chrome and
    Windows' memory compression; 32 GB of programs on 15.7 GB of RAM). The GPU stayed steady: the first sound 0.2 to
    0.5 s after the answer, a whole answer made 8 times faster than it is spoken. Kairo installs sherpa-onnx's own
    NVIDIA build (the same version, from sherpa-onnx's own wheel list only) and two more NVIDIA packages (the CUDA
    runtime and cuFFT, next to the cuBLAS and cuDNN Whisper already uses). The GPU is used only when an NVIDIA GPU
    is there and every NVIDIA file loads; otherwise the CPU.
  - **Same mix as me (my choice):** an English question gets an English answer; a Hinglish question gets Hinglish,
    written in English letters (WhatsApp style) and spoken with Hindi sounds. The brain's spoken style says so.
  - **Kairo's own pronouncer** (`interfaces/pronounce.py`): sherpa-onnx silently skips every word that is not in
    Kokoro's word list (178,401 English words): "opened", "80" and every Hindi word. So Kairo turns the text into
    Kokoro's sound symbols itself: the word list, word endings (-s, -ed, -ing), numbers and units as words, short
    capital words spelled (P D F), Hindi words by a word list plus spelling rules, and unknown English words
    (names) by espeak-ng: the same open reader Kokoro's own pronouncer uses for unknown words (GPL-3.0, a separate
    library loaded through `espeakng-loader`, 9 MB).
  - **Sentence by sentence:** the answer is cut into sentences, and the next one is made while one plays, so the
    first sound comes after one sentence, not after the whole answer.
  - **Windows' voice stays** as the fallback: the model not downloaded, or VOICE = "windows".
- **Other options:** Kokoro through PyTorch with misaki (its official pronouncer: PyTorch and spaCy, about 2 GB);
  kokoro-onnx (espeak for every word: worse English than the word list); Goonj (a Kokoro made for Hinglish: needs
  PyTorch, trained on machine-made speech, no quality numbers); Kyutai Pocket TTS and Qwen3-TTS (no Hindi);
  Kokoro's Hindi voices (a Hindi accent on the English words too); cloud voices (cost money, send every answer out).
- **Why:** The most natural open voice that runs fast on my CPU, through a library Kairo already has. Whisper
  understood every test sample, English and Hinglish.
- **Trade-off:** Hindi from English letters is a guess ("th" can be थ or ठ): common words are in a list, the rest
  follow rules, so a rare Hindi word may sound a little off. A 325 MB model, about 450 MB more for the NVIDIA build
  and packages, and about 1 GB more memory in the panel while the voice is loaded (on the CPU it would be about
  600 MB, but too slow on this laptop). At first the voice started only when Claude's whole answer was in; D-69
  now starts it while Claude is still writing.

### D-67: Kairo's hands in every browser: any tab, any of MY Chrome profiles, no extension needed (2026-12-26)
- **Problem:** Kairo worked only in the one Chrome profile with its extension (Profile 3 of my 25), and only in its
  purple tab group. Chrome lets an extension be added only by hand, one profile at a time, so "everywhere" could not
  come from the extension.
- **Decision (my choices):**
  - **Screen hands only (my choice):** three new tools in desktop_server, `click_on_screen`, `press_keys` and
    `scroll_screen`, built on the eyes (D-65). Kairo looks, clicks a mark (or a spot in the picture), then
    `watch_screen` shows the result. Windows' own SendInput moves my real mouse pointer, so I see each step, in
    any browser (Chrome, Edge, Brave, Firefox) and any tab. The extension stays for its own tabs (more exact).
  - **Any tab (my choice):** the hands click tabs in the tab strip like I do, and act in any tab.
  - **Only my profiles (my choice):** each Chrome window carries its profile's taskbar ID
    ("Chrome.UserData.Profile13"). `MY_CHROME_PROFILES` in config.py lists mine (Kairo cannot change it). A window
    of another profile (a friend's account) is blacked out on the screen, left out of list_windows, switch_window
    and type_text, and never clicked. Unreadable = not mine.
  - **Still browsers only:** other apps keep D-46 (show and type, no clicks). Hands in every app is a later choice.
  - **Rules for every click and key:** a mark from the latest look (never from before a Stop), the thing there is
    still what Kairo saw, not covered (Kairo's window, password apps, someone else's profile, bank and password
    sites, unreadable sites), the browser in front, the kill switch right before. Buying: never. Deleting: never by
    Kairo's hand (it tells me what to click; a card for screen clicks can come later). Send, post, submit, log in, and
    Enter outside the address bar or a search box: the countdown (D-64). Keys that type text go through type_text;
    F12 and Ctrl+Shift+I/J/C (developer tools, where typed text runs as code) and Delete outside a text box: refused.
- **Other options:** The extension in all 25 profiles by hand (10-15 minutes, and again for every new profile);
  publishing it on the Chrome Web Store (then one click per profile, but $5 and days of review); Chrome's debugging
  port (a network port, and Chrome no longer allows it on the normal profile); removing the purple-group rule from
  the extension (it would still reach only Profile 3).
- **Why:** The screen is the one thing every profile, browser and tab has in common: this is how Skydive-style
  agents work. The profile ID check keeps other people's accounts out without asking them to do anything.
- **Trade-off:** Clicking by the screen is slower than the extension (a look, then a click, then a watch) and needs
  the browser in front: Chrome shows a page's buttons only then. An unnamed icon button cannot be judged by its name
  (Kairo treats it as a normal click). A delete must be clicked by me for now.

### D-66: Better ears: a voice lock (only my voice asks) and a Hinglish speech model (2026-12-26)
- **Problem (seen in a real call):** Kairo "heard" sentences nobody in the room said ("I'm going to make a video of
  this video", "Thank you so much"): the YouTube video's sound, and Whisper inventing words from noise. And my Hindi
  came out in Devanagari or wrong ("YouTube कोलो").
- **Decision (my choices):**
  - **The voice lock:** Kairo learns my voice once from 5 sentences I read (`--enroll`): a voiceprint of 192 numbers
    from CAM++ (3D-Speaker, run by sherpa-onnx; Apache 2.0; 28 MB, on the CPU, ~50 ms a sentence), kept only in
    `%LOCALAPPDATA%\Kairo\voiceprint.npy`, never sent or logged. Then each sentence is checked:
    - **my voice:** asked, as before; only my voice wakes Kairo ("Wake up Kairo");
    - **another person in the room:** may only STOP: "Kairo stop" (kill switch), "no" during a send's countdown,
      "bye" in a call. Anything else is ignored (my choice: "anyone in the room can stop");
    - **the laptop's own speakers (YouTube):** never counts, not even "Kairo stop". Kairo already hears the speakers
      for the echo canceller (D-43); it now keeps their last 15 s in memory and, for a short sentence from a voice
      that is not mine, writes down what the speakers played and compares the words (60% the same = the video).
    - No voiceprint = no lock (as before). A lock that cannot check (model missing) never lets a voice ask.
    - Live words of another voice are never shown, so a video's "no" cannot cancel a send early.
  - **Hinglish (my choice: "written in English letters, like WhatsApp"):** Oriserve's Whisper-Hindi2Hinglish-Apex
    (Apache 2.0), a fine-tune of large-v3-turbo (the model Kairo already used, so the same speed) that writes Hindi in
    English letters: "ab youtube kholo". Kairo converts Oriserve's own files ONCE, at a pinned version, into
    faster-whisper's format (`--download`, in a temporary uvx environment: Kairo never installs PyTorch).
    `HEAR_MODEL` in config.py; large-v3-turbo stays as the fallback.
- **Other options:** Maya Transcribe (Qwen3-ASR fine-tune, the best self-reported Hindi scores) writes Devanagari, and
  needs PyTorch (~2.5 GB). AksharSTT (tiny, CPU) also writes Devanagari. A ready-made converted Apex from a stranger's
  account: I convert Oriserve's own files instead (supply chain). For the voiceprint: ERes2Net and TitaNet scored
  worse on Windows' three voices (same voice 0.65 / 0.61 at worst vs 0.70 for CAM++). Pyannote: needs PyTorch.
  Only my voice for everything (also stops): a video could not stop Kairo, but neither could a friend.
- **Why:** The ears are the front door: if Kairo hears a video as me, nothing after it matters. A stop must stay easy
  for anyone (safe), and asking must be only mine.
- **Trade-off:** The voiceprint needs 5 sentences once. A cold or a whisper may lower my match (then I am asked
  again, nothing bad happens). The speakers check costs one extra Whisper pass, only for another voice's short
  sentence while something plays. Without echo cancel Kairo cannot tell a video from a person (it then lets a
  stop through, never a question). Apex is less accurate than large-v3-turbo on pure English, by its maker's notes.

### D-65: Kairo's eyes: look at the whole screen when a task needs it, with private windows blacked out (2026-12-26)
- **Decision (my choices):** Kairo can see my screen, like Skydive, through two READ tools in `desktop_server`:
  - `look_at_screen`: every monitor (or one, or a zoomed area), one picture each, plus numbered **marks** on the
    things to click or type in (buttons, links, text boxes, tabs, menu items, the taskbar), each with its kind,
    name, app and screen pixel. The marks come from Windows' **UI Automation** (the accessibility system screen
    readers use), drawn on the picture ("Set-of-Marks"), so step 3 (hands) can later say "click 12".
  - `watch_screen`: Kairo watches the screen ON THE LAPTOP, 10 small grey copies a second, and only looks (and
    sends) at the moment that matters: "change" (something changed, then stood still: the new window is ready) or
    "settle" (nothing moved for a second: the page finished loading). Up to 60 s; the kill switch ends it.
  - **When:** whenever a task needs it, the AI decides (my choice); not a stream all the time.
  - **Privacy before anything leaves (my choice "secrets + sensitive windows"):** solid black over Kairo's own
    panel, password managers and Windows' password/PIN prompts, a browser window on a bank, payment, trading or
    password site (`web_rules`) or the browser's own password/payment/settings pages, a browser window whose
    address Kairo cannot read (fails closed), and every menu or pop-up of those. Then OCR on the laptop covers
    every secret-looking word (the same code as `view_image`, D-29); no OCR = nothing is sent. A covered window
    is black only where it really shows (solid app windows in front hide it; see-through overlays never count).
    Secret-looking names of buttons are hidden too. Locked screen: refused. The window list fails: refused.
  - **All monitors** (my choice). Pictures are never saved or logged (the log has counts only), and looking marks
    the chat private (D-37).
- **Open source used:** `mss` (MIT) grabs the pixels: maintained, all monitors at once, real pixels on a scaled
  screen. Windows' own UI Automation for the marks, which is what Microsoft's UFO2 and Windows-MCP use: exact
  names and boxes, free, on the laptop.
- **Other options:** A live video stream like Skydive (GPT-6.1 Terra watches continuously): my brain (Claude Code)
  takes pictures, not video, and a constant stream would send far more of my screen to the cloud. DXcam (faster
  DXGI capture): one monitor at a time and it breaks when screens change; mss at ~10 grabs a second is enough for
  watching. OmniParser v2 or IBM's ScreenParser (a vision model finds buttons in pixels): useful for apps without
  UI Automation (games, some Electron apps), but a heavy GPU model and OmniParser's detector is AGPL: kept for
  later. Blurring instead of black: blurred text can sometimes be read back (D-29).
- **Why:** Seeing is what makes Skydive fast: it acts, sees what happened, and goes on. With marks the AI knows
  exactly what each thing is and where, instead of guessing from pixels; watching locally means it waits for the
  right moment without sending a picture every second.
- **Trade-off:** A look costs about 1,600 tokens per monitor of my Pro plan, plus the marks list. A 2560 px
  screen is shrunk to 1568 px, so small text needs `area` to zoom (the OCR words help too). A browser window
  without a readable address bar (some web-app windows) is blacked out. Chrome only shows its page's buttons
  while it is in front. Clicking from marks waits for step 3 (hands), which needs its own safety rule.

### D-64: Only deleting asks; sending waits a 3-second countdown; Kairo talks like Skydive (2026-12-26)
- **Decision (my choice):** Kairo asked me to approve almost every step of a task, and talked through every step.
  Skydive just does it: it pauses a few seconds before something it cannot take back, says little, and I can cut
  in any time. So:
  - **A card only for what cannot easily be undone:** `delete_files`, `delete_matching`, `uninstall_app`, a browser
    click that deletes or removes something (`web_rules.click_deletes`), and typing into a code editor on Kairo's
    own folder (Kairo never changes itself without my OK). Everything else happens at once: moves, renames and new
    folders anywhere READ can look (journaled, undoable; `WRITE_ROOTS` and the bulk limit are gone), opening any
    allowed site, typing, clicking links, and `remember`, also after the chat read a file or a page.
  - **Sending waits a countdown (`agent/countdown.py`, `COUNTDOWN_SECONDS` = 3):** a click that sends, posts, logs
    in or submits, Enter outside a search box, and Enter or a line break from `type_text`. The tool itself pauses:
    it writes one row to `%LOCALAPPDATA%\Kairo\countdowns.db`, and Kairo's window shows "Sending in 3..." with the
    text and a Cancel button; the K button turns red with the seconds (a click on it cancels); in a call Kairo says
    "Sending in 3." and a short "no", "cancel", "ruko", "mat bhejo" or "नहीं" cancels it, even half-said (live
    words). The kill switch raises, so the tool ends. For `type_text`, the text is typed first and the countdown
    comes before Enter, so I see what will go. The AI is told "cancelled: do not try again".
  - **Talking like Skydive:** in a call the AI writes only "On it." before its first tool, nothing between tools,
    and one short sentence at the end; no follow-up questions unless it truly cannot go on. And the panel says
    only the FIRST progress words of a question out loud, so even when the AI narrates, I hear it once.
- **Unchanged:** bank, payment, trading and password sites and buying (never); passwords, codes and card numbers
  (`browser_hand_over`, my turn); terminals, the Run box and password fields for `type_text`; the blocked areas;
  the kill switch; the undo journal; no MCP tool can approve, cancel or hurry anything. A countdown is not an
  approval: nobody says yes, only my no can stop it. The old card kinds (move, rename, browser open/type, remember)
  stay in `approvals.ACTIONS`, so a card made just before this change can still be decided.
- **Other options:** Keep cards after private data (D-37's protection against a page telling the AI to send my
  data away): safer, but it was the card I met on almost every task. A countdown on every change, not only sends:
  slow and noisy, and moves are undoable anyway. A longer countdown (5 s): safer for a spoken "no", but it felt
  slow; the live words make 3 s enough.
- **Why:** I approve what cannot be undone (deleting, uninstalling) and stay in control of what leaves the laptop
  (a 3-second window to say no), while everyday work just happens, like Skydive.
- **Trade-off (what I gave up, on purpose):** D-37's private-data cards, D-38's trusted-site rule for cards, D-32's
  bulk limit and the WRITE zone of D-27 no longer ask. A web page or file that tricks the AI could now make it open a
  site with my data in the address, type it somewhere, or remember something false, without asking; only a SEND
  still gives me 3 seconds. A move in Downloads happens without a card (but can always be undone). Reading still
  marks the chat private, so the rule can come back by changing one place per tool.

### D-63: Real-time ears for calls, step 1 of "Kairo like Skydive": open-source parts on the same pipeline (2026-12-26)
- **Decision:** I want Kairo as powerful as OpenAI's Skydive (Dec 2026: one cloud model hears my voice, watches a
  live video of my screen and clicks and types anywhere, starting while I still talk). Kairo gets there in steps:
  1 ears, 2 eyes, 3 hands (hands change D-46, so they wait for a rule I approve). Step 1, built now, keeps the same
  pipeline (mic → Whisper → brain → voice) and makes each part real-time with open-source pieces:
  - **1a Smart Turn v3.2** (pipecat-ai, BSD-2, 8 MB ONNX, ~30 ms on the CPU, 23 languages: Hindi 90%, English 94%
    on its 31,527-recording benchmark) hears whether I FINISHED my sentence, from how it sounds. Asked after 0.3 s of
    quiet: finished = the turn ends; not finished ("open the... um") = Kairo waits up to 2 s. Its input is made with
    faster-whisper's own log-mel code, checked equal to Smart Turn's `transformers` code (max difference 0.0000008),
    so no new library. Downloaded once with `--download`; missing or broken = the old 0.8 s rule, never a dead mic.
  - **1b Live words:** every 0.5 s of talking, Whisper writes a fast draft (one guess instead of five) of what I
    said so far, shown under the orb. Only on the GPU, and only when Whisper is free: the real text never waits.
  - **1c The call keeps listening while Kairo works.** Before, the mic was closed from my question until the answer:
    what I said then was lost. Now what I say is shown at once, Kairo says "Got it, right after this", and it is
    asked right after the current answer. Every listen in a call watches Kairo's voice (its echo is not me; talking
    over it stops it). "Kairo stop" is the kill switch and "bye" hangs up, as before; both drop what waited.
- **Other options:** One speech-to-speech model like ChatGPT's voice (Kyutai Moshi, NVIDIA PersonaPlex,
  Sophon-Realtime): 7B+, mostly English, weak at tools, and it would replace the brain that holds Kairo's rules. The
  cloud (OpenAI Realtime API, Gemini Live, Skydive itself): closest feel, but my voice and screen leave the laptop,
  it costs per minute, and it would be a brain outside Kairo's tool rules. Pipecat as the whole voice pipeline now:
  a big rewrite before measuring what helps. LiveKit's turn detector (Qwen 0.5B, ~400 MB, lists Hindi): heavier.
  Mixing what I say into the running task: Claude Code takes one message at a time, and a half-changed task is
  worse than a short wait.
- **Why:** Step 1 is what I felt was broken (cut off mid-thought, words lost while Kairo worked, nothing shown while
  I talked), it needs no new safety rule, it runs on my laptop (RTX 3070 Ti, 8 GB), and each part can be measured.
  Measured with a spoken sentence through a fake mic at real speed: text ready 0.81 s after the voice stops (was
  1.26 s), with 7 live drafts while talking.
- **Trade-off (what I gave up):** Smart Turn misjudges about 1 in 10 Hindi turns (a wrong "not finished" costs up
  to 2 s). Drafts use the GPU while I talk. Something said while Kairo works waits for the current task; there is
  no "cancel just this task" yet (only the kill switch). Still three steps, not one model: never quite Skydive's feel.

### D-62: File memory: when Kairo reads a file, it keeps what the file is about as numbers only (2026-12-26)
- **Decision:** Phase 4b, inside D-61's choice "remember files Kairo reads", for U2 ("the PDF about DBMS from last
  week", even when it is called unit3.pdf):
  - **Only numbers, never the text.** When `read_file` reads the FIRST part of a file, Kairo stores its full path,
    name, kind and the embedding of "File name: <name>" + its first 2,000 characters (secrets already hidden by
    read_file, D-20). The text is not stored, so memory.db never becomes a copy of my files.
  - **Found with `search_memory`**, which now returns facts AND files. A file that is gone, or now in a blocked area,
    is dropped (and its row removed), like lists hide blocked items. Each hit shows the file's CURRENT modified
    date, so the model can check "last week". `forget(number, kind="file")` deletes a file's memory.
  - **Ollama off when the file is read:** only the name is kept (found by words). It cannot be embedded later,
    because the text was not kept.
  - **Memory never breaks read_file:** the name is noted at once; the embedding is made in the background (the
    first call loads the model: 15 s on this laptop, measured), so read_file never waits. It is saved only if Stop
    was not pressed meanwhile (D-31). Any problem is ignored (logged as "file_memory": "skipped", never the text).
    A first try with a 10 s time limit lost the first file after Ollama started, exactly U2's case.
  - Evals get `before = "..."`: a first question in its own conversation, so U2 is tested across two chats.
- **Other options:** A real summary by the model (qwen3:8b takes 10-30 s per file, and the summary is text about my
  file kept on disk); storing the first part of the text (a copy of my files in memory.db); indexing folders in the
  background (D-61 said no); noting every part of a long file (more embedding calls for little gain).
- **Why:** U2 needs "what is this file about", not the file itself. An embedding answers that, and numbers are far
  less private than text. Kairo already read the file for me, so noting it costs one local call and no new reading.
- **Trade-off (what I gave up):** Kairo only knows files it has read before. Only the start of a file counts, so a
  long PDF whose first pages are a title page may embed poorly. With no text kept, a file read while Ollama was off
  is found only by its name. An embedding still says something about the file (it is private data, so reading
  memory marks the chat private, D-61).

### D-61: Memory: its own MCP server, search by meaning with Ollama, saved only when I ask (2026-12-26)
- **Decision:** Phase 4 (my four choices):
  - **Its own MCP server, `servers/memory_server.py` ("kairo-memory")**, with `remember` (WRITE), `search_memory`
    (READ), `show_profile` (READ) and `forget` (WRITE). The logic is plain Python in `agent/memory.py`; the server
    is a thin wrapper. Both brains get it: Claude Code is locked to Kairo's MCP servers (D-15), so memory inside
    the own loop only (TOOLS.md's first plan) would leave my default brain without memory.
  - **Search by meaning with a local embedding model** (`nomic-embed-text` in Ollama, `EMBED_MODEL` in config.py),
    vectors stored in SQLite (`%LOCALAPPDATA%\Kairo\memory.db`, which Kairo's tools can never open). If Ollama is
    off, search falls back to keywords (SQLite FTS5), and a fact saved meanwhile is embedded at the next search.
    Each vector remembers its model, so a new model never compares with old vectors. Nothing leaves the laptop.
  - **Saved only when I ask** ("remember that…"). Memory poisoning: a file or a web page could tell the AI to
    "remember" something false that steers Kairo later. So once the conversation touched private data (a file, a
    picture, a page: the D-37 mark), `remember` makes a card that shows the exact fact. Window titles and Kairo's
    own memory do not count. A fact that looks like a secret is refused: secrets live only in Credential Manager.
  - **`forget` really deletes** (by number, like undo, never by words). No undo journal for memory: forgetting is
    the point. Reading memory marks the conversation private (it IS my private data), so the lethal-trifecta rules
    (D-37) apply after it. Facts and queries are never logged, only their length.
  - File memory for U2 (what a file is about, saved when Kairo reads it) comes next, in step 4b.
- **Other options:** Memory inside the own loop only (no memory for Claude Code); keyword search only (no meaning:
  "money" never finds "salary"); a Python embedding library (sentence-transformers needs PyTorch, ~2 GB); Kairo
  saving facts by itself (smarter, but poisoning and private things saved without my knowing); indexing my folders
  in the background (much bigger, reads many private files); forget with undo (a forgotten fact would still exist).
- **Why:** Memory is private data about me, so it follows the same rules as my files: on the laptop, shown to me,
  deleted when I say so, and never changed by text the AI read somewhere. Ollama is already here, so meaning-search
  costs no new package. One server means one set of rules for every brain.
- **Trade-off (what I gave up):** One more server starts with every question (about a second). Meaning-search needs
  Ollama running; without it only words match. Kairo forgets nothing on its own and learns nothing I do not tell
  it. Comparing every vector in Python is fine for hundreds of facts, not for millions (then a vector index).

### D-60: The nudge: words that promise a step or ask in words do not end the task, once per question (2026-12-26)
- **Decision:** Found by the first real eval run (EV-14, 8 of 10). The own loop ends a question when the model answers
  with words and no tool call. qwen3:8b sometimes stops too early: on a promise ("Let me check if there is a file
  named todo.txt…") or by asking in words ("Would you like me to move them?") instead of calling propose_plan.
  Two changes in `agent/loop.py`:
  - **Two rules in the prompt:** a message without a tool call ends the task, so never end on what you are about
    to do; never ask in words whether to change things, call propose_plan.
  - **The nudge, in code:** when the LAST sentence of a tool-less turn is a promise (`let me…`, `I will…`, `I'm
    going to…`, not "let me know" and not "I will not") or an offer (`would you like`, `do you want`, `shall I`,
    `let me know if you'd like…`), Kairo does not end the question. It adds one `[Kairo: …]` note (go on with a
    tool, call propose_plan, or give the final answer) and asks the model again. **Once per question**: a second
    unfinished turn ends the question. If the model calls no tool after the nudge, the answer is BOTH texts (only
    the longer one if one holds the other): its reply to the nudge once replaced an answer that named the files
    (remember_pdf, 2026-12-26). It counts as a step (MAX_STEPS still holds) and is logged as "loop_nudge"
    (step number only, never the words); the panel shows "the model stopped too early: told once to finish".
- **Other options:** The prompt rules alone (measured: organize 0/1 → 2/3, read_note stayed 0/3, the model still
  asked "Would you like me to…?"); an AI judge that decides if a turn is finished (one more model call every time,
  and it can be wrong too); always ask "are you done?" after words (doubles the calls of every simple answer);
  a better error from read_file for a folder (tried: the model passed the hint on to me as advice and stopped
  sooner, 2 calls instead of 4, so it was reverted); a bigger model (too slow on this laptop).
- **Why:** The same lesson as D-58: a small model does not reliably follow rules written in words, so the part that
  matters is held by code. A regex on the last sentence costs nothing, and it never runs a tool by itself: it only
  gives the model one more turn. Every safety rule still lives in the tools.
- **Trade-off (what I gave up):** The regex only knows the English phrases I listed; a promise in other words is
  missed, and a real final answer that happens to end with "Shall I…?" costs one extra model call. One nudge cannot
  fix a model that misunderstands the task: read_note still fails because qwen3:8b passes the folder instead of
  `folder\todo.txt`, then says so to me (measured with the nudge: read_note 0/3, organize 3/3).

### D-59: The first eval: 10 tasks from the plan, automatic checks, real Kairo, cards always refused (2026-12-05)
- **Decision:** Step 7c. `evals/tasks.toml` holds 10 tasks, `evals/checks.py` the automatic checks,
  `evals/run_evals.py` runs them: `uv run python -m evals.run_evals` (own loop) or `--brain claude_code`.
  - **The tasks come from the plan, not from me (my choice).** Only one real request was saved, so the 10 are
    written from the use cases, including U1, U4 and U9 (Phase 2's "done when"), each marked `source = "plan"`.
    Real requests replace them as they come. The one real request (remove Grammarly) is left out: its card would
    uninstall a real program.
  - **Real Kairo, on purpose.** The same servers, rules and data folder as the terminal. The kill switch lives in
    that data folder (`stop.json`), so Ctrl+Alt+K, the panel's Stop or Ctrl+C stop the eval, and no later task starts.
  - **Changes only in practice folders.** A task with files gets a NEW folder `sandbox/evals/<run>/<task>-<n>`
    (inside a WRITE root, so no card is needed). It is never reused, and the runner never deletes anything (D-24).
    The one exception is U9, which really opens VS Code and plays music; the runner says so before it starts.
  - **An eval never approves anything.** Every card a task makes is refused right after ("by terminal": the runner
    is a terminal program I start), so it can never run, not even from the panel. Plans get "ok" from the runner,
    which is allowed because a plan's ok is only "this is what I meant" (D-58), never an approval.
  - **Automatic checks, no AI judge.** Which tools ran (read from the activity log, so it works for both brains),
    what the answer says (a pattern), which files are where afterwards, cards, plans. Numbers per task: seconds,
    model calls and tokens (from the own loop's step lines; Claude Code does not log them), tools, plans, cards.
  - **Results:** a table in `evals/results/<run>-<brain>.md` (no answers, home folder as ~, fine to commit) and
    every detail with the answers in a `.jsonl` that git ignores.
  - TOML, not the YAML the plan named: Python reads TOML itself (`tomllib`), so no new package.
- **Other options:** Wait until I have 10 real requests (honest data, but Phase 2 stays open); a separate data folder
  for evals (the kill switch would no longer reach them); my real Downloads and Desktop (not repeatable, and moves
  outside the sandbox become cards); an AI judge (Phase 5: costs calls and can be wrong itself); recording tool calls
  inside the own loop (would not work for Claude Code); deleting old practice folders automatically.
- **Why:** One good demo proves nothing about an agent. A fixed set of tasks with automatic checks gives the same
  verdict every time, so I can compare two brains, or Kairo before and after a change (a regression).
- **Trade-off (what I gave up):** The tasks are my guesses at what I will ask, not my real words. Automatic checks
  only see what I thought of checking (an answer can match the pattern and still be wrong). Tool lines are read
  from the shared activity log, so using Kairo during an eval mixes in other lines. Practice folders pile up in
  sandbox/evals until I delete them by hand.

### D-58: Plan first when a task makes 2+ changes, held by Kairo's code; retry once, then report clearly (2026-12-05)
- **Decision:** Step 7b of the own loop (`agent/planner.py`, `agent/loop.py`). My choice: a plan for 2+ changes.
  - The model gets one extra tool that only the loop knows, `propose_plan(steps)`. It never reaches a server.
  - **Kairo's code decides when a plan is needed, not only the model.** Each server already tags its tools READ,
    WRITE or DANGEROUS (`kairo_level`). Without my ok on a plan, a question may make ONE change; a second change
    (in the same turn or later) is held, and the model is told "plan first". A tool with no tag counts as a change.
    Looking around (READ) never needs a plan, so "open Notepad" or "how much space?" stay quick.
  - **The question pauses at the plan.** `loop.ask` returns the steps in `Reply.plan`; the terminal shows them
    numbered and asks "ok, no, or what to change"; `loop.answer_plan` goes on in the same conversation (the
    servers start again, everything the model saw is kept). ok runs it, no ends it, other words make the model
    plan again. Nothing changes while a plan waits. The step limit and token budget cover the whole task.
  - A plan dropped by the kill switch (even after a quick Resume) or older than `APPROVAL_MINUTES` never goes on.
  - My ok only says "this is what I meant". It is NOT an approval: a DANGEROUS step still makes its own card from
    the ticket (D-25), and every tool still checks its own rules. So the plan may be the AI's words.
  - **Retry once, then report clearly.** A passing problem in Ollama (its error 5xx, like "llama runner process has
    terminated" when the GPU is full, or a connection that broke mid-answer) is asked once more after 2 s, with the
    kill switch still checked; a second one is a clear error. Ollama closed, a missing model or a 3-minute timeout
    are told at once. The loop never repeats a TOOL by itself (a WRITE could happen twice, a DANGEROUS tool could
    make two cards); the model may try a call again once, and the same call (tool and arguments) failing twice
    ends the question with the reason.
- **Other options:** A plan for every change (about 20 s more with the local model, even for "open Notepad");
  only when I type "plan:" (a big task I forget to mark gets none); the model alone decides (a small model
  forgets, and a rule only in the prompt is not a rule). Asking "ok?" inside the running loop, with the servers
  still connected: the terminal would read my answer inside `asyncio.run`, where Ctrl+C first cancels the task
  instead of raising, and a reading thread could not be stopped and would steal my next line. Pausing and
  returning keeps the terminal's input simple, and the loop already starts its servers for each question.
  Retrying tools automatically; an error limit across all tools (the step limit already covers it).
- **Why:** "Plan, then act" is a standard agent pattern, and the plan is where I can say "no, not like that"
  before anything changes. Putting the trigger in code means it holds even when qwen3 forgets the rule, the same
  idea as every safety rule in Kairo (rules in code, the prompt only explains). Retrying only what is safe to
  repeat (a model call) is the honest version of "retry once".
- **Trade-off (what I gave up):** The first change of a task can happen before the plan if the model does not plan
  on its own (it is a WRITE, so journaled and undoable, or a DANGEROUS card). A plan costs one more model call.
  The plan is free text, so Kairo cannot check that the model only does what the plan says (the tools' own rules
  still hold). The plan lives only in the terminal's memory: closing the terminal drops it.

### D-57: Kairo's own agent loop, with a local model (qwen3:8b in Ollama), beside Claude Code (2026-12-05)
- **Decision:** `agent/loop.py` is Kairo's own loop (Phase 2). It starts Kairo's MCP servers as their client (stdio,
  like Claude Code does), asks each for its tools, and sends the rules, the conversation, the question and the
  tool list to a model. If the model asks for tools, the loop calls them through MCP and sends the results back;
  words alone are the answer. The model sits behind one small interface (`agent/model.py`:
  `chat(messages, tools) -> Turn`). The first one is qwen3:8b in Ollama on this laptop: Kairo is only its client
  on 127.0.0.1, so nothing leaves the laptop. The terminal picks the brain: `.\kairo --own-loop`, or
  `BRAIN = "own_loop"` in config.py. Claude Code stays the default.
  - Limits per question: 10 model calls and 120,000 tokens. The kill switch is checked before every model call
    and every tool call, and a model call in progress is dropped within 0.25 s.
  - Only the files, system and desktop servers. The browser's long, careful steps (D-36) stay with Claude Code.
  - Safety stays in the servers: the same `check_path`, the same cards (D-25). The loop has no safety code of its
    own, and it returns the same Reply as `brain.ask`, so the terminal shows its cards the same way.
  - The conversation keeps questions and answers (the last 10), not each question's tool steps.
  - qwen3's "thinking" is off (much slower) and the temperature is 0 (the same question, the same steps).
- **Other options:** A framework (LangGraph, the OpenAI Agents SDK): Phase 8, once I know what they hide. The
  Claude API: paid per token (D-09). Replace Claude Code with the local model: too weak for hard tasks. Give it
  the browser too.
- **Why:** When Claude Code runs the loop, my code never does (D-01, D-09). Writing it is the only way to really
  learn tool calling, budgets and stopping. The Model interface lets the evals (Phase 5) ask two brains the same
  questions, and a paid API later is one more class. A local model keeps private questions on the laptop.
- **Trade-off:** It is slower and weaker than Claude Code. In the first real run, "What's my battery level?"
  took 61 s (the first call also loads the model) and "free space on C:" took 24 s. Each model call sends about
  4,900 tokens, mostly the tools' descriptions. The panel's Whisper models share my 8 GB GPU, so qwen3:8b with a
  16k context runs 20% on the CPU. Pictures and the browser are Claude Code only.

### D-56: "Kairo stop" by voice presses the kill switch; a voice can never resume (2026-12-05)
- **Decision:** Saying "Kairo stop" (or "stop Kairo", "Kairo, please stop now"; the whole sentence) presses the
  kill switch (D-31) as a new switch, "voice". Two places hear it:
  - The "Wake up Kairo" listener (built-in mic, D-45) now stays open while Kairo WORKS. Only "Kairo stop" counts
    then; "Wake up Kairo" and everything else are dropped, never logged.
  - A call or a Voice question hears it in its own mic, and presses the switch instead of sending it to the AI.
    The built-in mic closes while they listen, and listens while a call is thinking (its own mic is closed then),
    never while I muted the call.
  Plain "stop" in a call still only hangs up; "Kairo, stop the music" is a request, not the kill switch.
  Resume stays a hand action (the panel's Resume button, or "resume" in the terminal): `resume("voice")` is refused.
- **Other options:** Listen for "Kairo stop" only while Kairo is free (useless: there is nothing to stop then);
  keep the call's mic open while it thinks (a bigger change to calls, D-21); plain "stop" as the kill switch (it
  already means "hang up", and "stop the download" would kill everything); "Kairo resume" by voice too.
- **Why:** The kill switch matters most while Kairo is DOING something on my screen (typing, clicking in Chrome,
  a big delete), and my hands may be away from the keyboard. Before this, nothing listened while Kairo worked.
  Stopping is always safe, so any voice may stop Kairo. Starting again is not: a voice in a video, or anyone in
  the room, must never resume it.
- **Trade-off:** The built-in mic is now open while Kairo works, not only while it is free (with the same rule:
  every other sentence is dropped at once). A TV saying "Carol, stop!" can stop Kairo; I press Resume. The menu
  switch that turns off "Wake up Kairo" turns this off too (the mic is off), so then only calls hear "Kairo stop".

### D-55: Kairo can uninstall a program, only after my card, with Windows' own uninstaller (2026-12-05)
- **Decision:** Two new tools in kairo-desktop. `list_installed_apps` (READ) lists the classic programs of
  Settings → Apps, each with whether Kairo may uninstall it and, if not, why. `uninstall_app(name)` is
  DANGEROUS: it only makes ONE card (D-25). After my OK, Kairo starts exactly the command Windows keeps for that
  program (its UninstallString: what Settings' Uninstall button runs). It never uses the "quiet" command and never
  adds flags, so the program's own window and Windows' administrator prompt can still ask me. An MSI program
  gets only `msiexec /x {its code}`, like Windows itself. Kairo then watches Windows' list for 20 s: gone =
  "uninstalled", else "finish it in its window". The kill switch stops the watching, never the uninstaller.
  Refused before any card, with the reason: parts of Windows, drivers and runtimes (Edge, WebView2, Visual C++,
  .NET, "Windows ...", chipset), what its maker marks NoRemove, what Kairo runs on (its folder, its Python, uv,
  Claude Code), uninstallers that run through cmd, PowerShell, RunDll32 and the like, and Microsoft Store apps.
  The code is in `agent/uninstall_actions.py`; the registry reading is in `agent/installed_apps.py`.
- **Other options:** Keep D-35's answer ("uninstall it yourself in Settings"); open Settings → Apps and let me
  click (Settings cannot open at one program); uninstall silently with the quiet command (no chance to say no
  in the program's own window); also Store apps with `Remove-AppxPackage` (a PowerShell command, and silent).
- **Why:** My choice, after a real request failed: "remove Grammarly" ended with Kairo saying it cannot uninstall
  (evals/real_requests.md). D-35 said "an uninstaller is a program", which is the risk: so Kairo starts only the
  uninstaller Windows itself registered for that program, after my card, exactly as Settings would. That is
  three checks: Kairo's rules, my card, then the uninstaller's own questions. The ticket remembers the program's
  place in Windows' list, so after my OK it is the same program (a new version = a new card). Uninstalling what
  Kairo runs on would break Kairo, which is like changing its own rules (D-07).
- **Trade-off:** An uninstall cannot be undone by Kairo (the card says so); I install it again. Store apps
  and odd uninstallers (3 NVIDIA programs use RunDll32) still go through Settings. Some uninstallers finish
  only after a restart, so "still listed" does not always mean "cancelled".

### D-54: Finish the core first: memory, evals and "ship it" before the rest of voice, screen and phone (2026-12-05)
- **Decision:** A new build order after `uninstall_app` (step 5) and "Kairo stop" (step 6): Phase 2 (my own agent
  loop), Phase 4 (memory), Phase 5 (evals), Phase 9 (ship it: README, demo, numbers). Then, as add-ons: the rest
  of voice (Phase 7), screen and web (Phase 10), always-on and phone (Phase 6), frameworks (Phase 8).
- **Other options:** Keep D-50's order (voice, screen and phone before memory and evals).
- **Why:** My choice: I want a finished project sooner. The agent loop, memory and evals are the heart of my
  three goals (agents, testing, a project I can explain end to end); a working README with real eval numbers makes Kairo
  "done" and demo-ready. The add-ons are big, and none of them is needed for that.
- **Trade-off:** Voice PIN approval, a natural voice, screenshots, web search, Telegram, calendar and email come
  after "ship it".

### D-53: No bank server in Kairo (2026-12-05)
- **Decision:** Kairo gets no `bank_server`. My existing bank MCP server stays separate and is never connected
  to Kairo. Use case U3 ("How much did I spend on food in October?") is dropped, and build step 4 no longer
  has a "bank cleanup". The rules that keep Kairo away from bank, payment and trading websites stay as
  they are (browser D-37, typing D-47).
- **Other options:** Clean up my bank server, add tests and connect it (the old plan in Phase 1); connect
  it with read-only tools only.
- **Why:** My choice: I do not want my bank data attached to Kairo. Kairo's brain runs in the cloud, so
  every tool result leaves my laptop (D-15, D-20), and bank data is the most private data I have.
- **Trade-off:** Kairo cannot answer questions about my spending. The learning practice "explain my bank
  server line by line" now uses one of Kairo's own servers instead.

### D-52: The path gate refuses what Windows would quietly change; property tests guard it (2026-12-05)
- **Decision:** `check_path` refuses two more things, before it reads the disk: a hidden control character
  (NUL, a line break, anything below code 32), and a name that ends with a dot or a space, like
  `token.json.` ("." and ".." are fine). Both come with a clear reason. New property-based tests
  (`tests/unit/test_path_properties.py`, Hypothesis) state four rules and try about 3,500 random paths
  on every run: an answer is never outside the allowed folder (PS-09), any text gets an answer and
  never a crash (PS-21), a blocked folder followed by any names stays blocked (PS-22), and Windows reads
  the answer exactly as Kairo checked it (PS-23). The two paths Hypothesis found are pinned with
  `@example`, so they are tried on every run, even on a fresh computer. On GitHub (CI is set),
  Hypothesis's built-in "ci" profile makes the random paths the same on every run.
- **Other options:** Only hand-written examples (I only test what I think of; I had not thought of a
  NUL); strip the dot like Windows does (then Kairo silently changes what the AI asked for, while
  everywhere else the rule is "refuse with a reason"); leave it (a name that does not exist yet, like
  `token.json.`, would let Windows create `token.json`).
- **Why:** Windows silently drops a dot or space at the end of a name. For folders that exist,
  `resolve()` already asks Windows for the real name, so `kairo.\config.py` was refused as "part of Kairo
  itself" (checked by hand first). But for a name that does not exist yet, Python keeps the dot and Windows
  does not: Kairo checked one name and Windows would use another. Small, but the gate must check exactly
  what Windows uses. On its first run Hypothesis found both problems: `'0.'` (Kairo checked `root\0.`,
  Windows opens `root\0`) and `'\x00'`, which made `check_path` crash with a plain ValueError instead of
  refusing. The gate itself held: no random path left the root, and no blocked folder opened up.
- **Trade-off:** A file whose name really ends with a dot (only made with special tools) cannot be
  reached. The property tests add about 9 seconds per run, because each path asks the real disk.

### D-51: ruff and pyright check the code on every push (2026-12-05)
- **Decision:** Two more checks in GitHub Actions, next to the tests: `ruff check .` (a linter: likely
  bugs and messy code, in under a second) and `pyright` (a type checker: wrong types, values that may be
  None). ruff runs with its own default rules and no settings; the exact version is locked in `uv.lock`.
  pyright runs in its "standard" mode on `agent/`, `servers/` and `config.py` (the `include` list in
  pyproject.toml). `interfaces/` (51 errors, mostly strict tkinter types) and `tests/` (166 errors, mostly
  fakes) join the list later, one folder at a time; the list only grows. Each check runs even when an
  earlier check failed, so one red run shows every problem. Locally: `uv run ruff check .`, `uv run pyright`.
- **Other options:** mypy (I measured it: 270 errors in 38 files, 21 of them only "this library has no
  type information", for psutil, winrt and others; it also needs extra settings because Kairo's folders
  have no `__init__.py`); pyright on everything at once (224 errors: one huge, risky change, mostly in
  tests); flake8, isort and black (three tools instead of one fast one); my own hand-picked ruff rules.
- **Why:** pyright is the engine inside VS Code's Pylance, so the red lines in my editor are the same
  errors CI reports. It found one real gap: `app_windows.py` could pass a NULL pointer from Windows to
  `wstring_at`. The other 6 errors in `servers/` were things pyright cannot follow (a flag that guards an
  optional import, an untyped `re.findall`); each now has a fix or a one-line ignore with its reason.
  ruff found 61 small issues: it fixed 47 itself (import order, unused `noqa` comments) and I fixed 14
  by hand. Locking ruff's version matters: ruff 0.17 changed its default rules, which is why my old
  `# noqa: E402` comments were suddenly "unused". An unlocked linter can turn CI red with no change of mine.
- **Trade-off:** Most of Kairo is not type checked yet (`interfaces/` and `tests/`). VS Code will show
  pyright's errors in those files when I open them. CI takes about a minute longer. `pyright[nodejs]`
  brings its own Node (about 40 MB), so no separate Node install is needed and nothing downloads at run time.

### D-50: New build order: my own agent loop before the rest of voice (2026-12-05)
- **Decision:** After build step 4 (Phase 1, rest), the order is: `uninstall_app` with a card (my choice
  after "Kairo can't uninstall Grammarly"; it gets its own decision when built, because it changes D-35),
  then "Kairo stop" by voice, then Phase 2 (my own agent loop), and only then the rest of voice (PIN
  approval, a natural local voice, the first sentence within 2 s).
- **Other options:** Keep the old order (all of voice first); jump to the agent loop now and leave step 4
  unfinished.
- **Why:** My first goal is to understand the agent loop, and Claude Code still does that part for me.
  It is the biggest gap in the project. Most of voice is done already. "Kairo stop" stays early
  because it is the kill switch (safety) and it is small.
- **Trade-off:** Approving by voice PIN and a natural voice come later; calls keep Windows' voices for now.

### D-49: GitHub Actions runs every test on a clean Windows computer after each push (2026-12-02)
- **Decision:** `.github/workflows/tests.yml` runs `uv run pytest` on GitHub's `windows-latest` computer after
  every push to main, every pull request, and from a button on the Actions tab. It installs exactly what
  `uv.lock` says (`--locked`), but skips the 3 NVIDIA packages (about 1 GB, only for my GPU). Tests that need my
  mic, speakers, Whisper models or Windows OCR already skip themselves there; `-ra` lists each skip and why.
  The two ready-made steps (checkout, setup-uv) are pinned to one exact commit, the job may only read the repo,
  and it stops after 20 minutes. Free, because the repo is public.
- **Other options:** Ubuntu (faster, but Kairo is Windows-only: junctions, the Recycle Bin, WinRT); a matrix of
  Python versions (Kairo targets 3.12 only); actions pinned by tag like `@v7` (a tag can be moved to other code,
  as happened to tj-actions/changed-files in March 2025); running ruff and a type checker too (next, Module 4).
- **Why:** "Works on my laptop" is not proof. A clean computer shows what my laptop hides. The first rehearsal
  (a fresh copy, outside my Desktop) failed 5 tests that only passed because Kairo lives at `~\Desktop\kairo`
  and has a `sandbox/` folder that git never saves. It also caught a flaky test that was a real kill-switch
  bug (K-14, DEVLOG 2026-12-02).
- **Trade-off:** About 5 minutes per run. Tests that need real hardware still only run on my laptop, so CI
  proves the logic, not the mic or the GPU. A pinned commit never updates itself: I bump it by hand.

### D-48: Kairo opens and scrolls chats in apps like WhatsApp Web (2026-12-02)
- **Decision:** Three changes in the extension's page script (page.js 11, extension 0.7.5). (1) An "entry" is a row
  of an app's list (ARIA role row, gridcell, listitem or treeitem, inside a grid, list, listbox or tree): a chat in
  WhatsApp, an email in Gmail. Only the innermost one with words is listed, named by its first line (the chat's
  name), with the rest as a preview. Kairo's click rules (web_rules.py) judge only the name, never the preview,
  so a last message saying "pay the fees" never blocks opening a chat, while an entry named "Pay now" is still
  refused. (2) A click is what a mouse does: press, release, click, on the part under the element's middle
  (WhatsApp opens a chat on the press, and apps often listen on an inner part). If a DIFFERENT control sits there
  (a "Delete chat" button in the middle of a row), Kairo presses the element it checked, never that control.
  (3) `browser_scroll` scrolls the page, or, where the page never moves, the biggest panel (the open chat's
  messages); with an element's ref, the panel holding it (the chat list). The answer says what scrolled.
- **Other options:** "act as a person" (a real mouse through Chrome's debugger) for every click in such apps
  (works, but needs my switch and shows Chrome's debugging bar each time); site-specific code for WhatsApp
  (breaks when WhatsApp changes its page); clicking at screen coordinates (blind).
- **Why:** In a call Kairo read WhatsApp but could not open a group: its chats were not buttons or links, so
  browser_read never offered them, and scrolling moved the page, which in WhatsApp never moves.
- **Trade-off:** apps that put real actions in list rows are judged by the row's first line only. More lines in
  browser_read on such apps (the `find` words keep it short).

### D-47: Kairo types anywhere, like my keyboard; Enter waits for my card (2026-12-02)
- **Decision:** `type_text` (desktop server, WRITE) types where a window's cursor is, in any app or any Chrome
  tab, with Windows' own Unicode typing (SendInput), so any letter, Hindi or emoji arrives exactly. My choice:
  plain text goes in at once, and ONE card (D-25) shows the window and the exact text first when Kairo would
  press Enter or type a line break (in a chat both can send), when the conversation touched private data (a
  file, a picture or a page, D-37; window titles alone do not count), or when the cursor is in a code editor
  (VS Code's Monaco) of a window on Kairo's own folder (with auto-save, typing there changes Kairo's files,
  D-14). Changed the same day: at first ANY window on Kairo's folder made a card, also for Claude's chat box
  there, which I did not want; UI Automation tells the code editor from the chat box. Before any key, every time (and again
  after my OK): never a terminal or command window, the Run box or Windows' system tools; the cursor must be in
  a text box (UI Automation, Windows' accessibility system, says so), never a password field, never a button
  (a typed space would press "Send"); in a browser, the address bar is read, and a bank, payment, trading or
  password site is refused (unreadable = refused). Kairo types in parts of 40 letters and stops at once if I
  switch away or press Stop. Line breaks are Shift+Enter (a new line). Tab and other keys are never typed.
  Typed text is never logged; the log has its length.
- **Other options:** a card for every typing (safest, slow: what I did not choose); dictation only (Kairo types
  exactly my spoken words, never its own text); keep typing only in Kairo's own Chrome tabs (D-36).
- **Why:** I want a fully personal agent: "type this in VS Code" or in a chat, without doing it myself. Enter is
  where typed text turns into an action (send, run), so that is where my OK belongs.
- **Trade-off:** Kairo cannot see my screen yet (Phase 10), so it types where the cursor already is; if the
  cursor is in the wrong text box, the text lands there (I can undo it with Ctrl+Z). A tricked AI could put text
  in a wrong place, but never press Enter. Windows does not let it type into admin windows.
- **Changes D-36** (typing only in Kairo's tabs): `browser_type` still works only there; `type_text` is the
  keyboard, and it may type at the cursor of any tab.

### D-46: Kairo switches between my open windows, and may see their titles (2026-12-02)
- **Decision:** Two desktop tools (`servers/desktop_server.py`, `desktop_logic.py`, `app_windows.py`).
  `list_windows` (READ) lists the open windows like Alt+Tab, front to back: a number, the app (from the
  program's own description, like "Visual Studio Code"), the title, minimized or not. `switch_window` (WRITE,
  dry_run) brings one to the front (restored if minimized) by its number, "previous", or words from its app or
  title: the window matching the most words wins, among equals the one used most recently, and the answer says
  how many matched. It only SHOWS a window: Kairo never clicks or types in other apps. Kairo's own panel and
  hidden, tool and "cloaked" windows are not listed. My choice: the AI may see the titles. Because titles hold
  private names, both tools mark the question private (D-37), so the browser then asks before a new site; the
  log has the app and the count, never a title.
- **Other options:** only the app's name goes to the AI and Kairo matches my words on the laptop, like Chrome tabs
  (D-36): more private, but Claude could not list my windows or pick "the one where Claude works" well;
  open_app again (it opened a NEW VS Code window instead of switching, what happened); pressing Alt+Tab (blind:
  it cannot choose a window).
- **Why:** I keep several VS Code and Chrome windows open, and in a call Kairo said it could only switch Chrome
  tabs. Windows lists the open windows in 6 ms.
- **Trade-off:** window titles (file names, chat names, email subjects) go to Claude in the cloud, and after
  listing them, a new website needs my card in that conversation.

### D-45: "Wake up Kairo": Silero and Whisper on the laptop's own mic (2026-12-02)
- **Decision:** The desktop app listens for "Wake up Kairo" with parts Kairo already has (`interfaces/wake.py`).
  Silero VAD cuts the BUILT-IN mic's sound into sentences (0.5 s before a voice until 0.8 s after it); only then
  Whisper small.en on the GPU (~0.2 s) reads the first 3 s. The sentence must START with the phrase: small words
  like "hey" or "okay" may come first, and Whisper's spellings (Cairo, Kiro, Caro, Carol) count. Then a chime and
  a call in the BACKGROUND; the words after the phrase are its first question, written again by the call's own
  Whisper (Hindi + English). Details:
  - **In the background:** the panel stays as it was (hidden stays hidden), so I can watch what Kairo does on my
    screen; the K button's ring shows the call (purple listening, amber thinking, green speaking) and a click on
    K shows the call screen. Only an approval card brings the panel above every window, for a moment (D-25).
    First version: the panel was pinned on top for the whole call; it covered my full-screen video and the
    Chrome window Kairo was trying to show me.
  - **Only the laptop's own mic** (Windows' "computer" container), never Bluetooth earbuds: opening their mic
    switches them to phone-call quality. Echo cancel is on (D-43), so a video on the speakers cannot wake Kairo.
  - **Never** while a call, a Voice question or an answer is going on, while Kairo is stopped (D-31; a phrase from
    before a stop never counts), while Windows is locked (or Kairo cannot tell), or when I switch it off: the
    K button's menu (until the panel restarts), or `WAKE_WORD = False` in config.py. The mic is closed then.
  - **Private:** a sentence without the phrase is dropped at once: never logged, kept or sent. The log says only
    when Kairo woke and how fast. A green dot on the K button shows when it listens; Windows shows its own
    "microphone in use" icon too.
- **Other options:** openWakeWord (a tiny model that only knows the phrase: ~0.2 s and it never knows other
  words, but "Wake up Kairo" must first be trained on Linux or Colab with several GB of data); Picovoice
  Porcupine (most accurate, needs an account key, free only for personal use); Whisper on the CPU (small.en took
  1.7 to 4 s per check, tiny.en 0.7 s and weaker with accents); whatever mic Windows uses (earbuds all day in
  phone-call quality).
- **Why:** my choice: no training, it handles my accent, and everything stays on the laptop. Measured: small.en
  on the GPU read the phrase in 0.18 to 0.2 s. Whisper always encodes 30 s of sound, so the CPU was too slow.
- **Trade-off:** Whisper writes down (in memory, for a moment) what people near the laptop say; a real wake-word
  model would never know those words. small.en stays on the GPU (~0.5 GB) while the panel runs, so the NVIDIA
  GPU cannot fully sleep. Kairo wakes ~1 s after I stop talking (0.8 s of quiet + 0.2 s), not 0.2 s.

### D-44: "Act as a person" is Kairo's own switch; the debugger is a normal permission (2026-12-01)
- **Decision:** Chrome NEVER lets `debugger` be an optional permission (its docs list it with devtools, proxy
  and a few others). It silently dropped it from `optional_permissions`, so my Allow button always failed with
  "Only permissions specified in the manifest may be requested" (D-41 could never work in real Chrome; my tests
  used a pretend Chrome that accepted it). Now `debugger` is a normal permission (extension 0.6.0), and
  "Act as a person" is Kairo's OWN switch, `actAsPerson` in the extension's storage: off until I turn it on
  on the extension's page, checked by background.js before every use. The storage is locked to the extension's
  own pages and service worker (`storage.local.setAccessLevel("TRUSTED_CONTEXTS")`), so page.js inside a web page,
  and so a web page, can never read or flip it. The AI cannot reach the extension's page either: Kairo works
  only in web tabs of its purple group. The rest of D-41 stays: tried only when a page needs a person, one tab,
  one action, then it lets go.
- **Other options:** drop "act as a person" (I press F myself: what I asked to stop); a second, optional
  extension only for the debugger (two installs, two version checks); keep trying `optional_permissions` (Chrome
  refuses it, by design).
- **Why:** it is the only way Chrome allows, and a switch that only I can flip keeps D-41's promise: mine to allow.
- **Trade-off:** Chrome now lists the debugger among the extension's permissions when it is installed, and a
  Web Store review looks harder at it (STORE.md explains it). Turning the switch off is one click.
- **Changes D-41.** Also: the extension's page got a new look (Kairo's dark colors, toggle cards, motion), built
  from two 21st.dev components rewritten in plain HTML and CSS, because an extension may only run its own files.

### D-43: A fast voice: streaming, on my GPU, Claude stays the brain (2026-11-30)
- **Decision:** Rebuild calls as a streaming pipeline that runs on my laptop's RTX 3070 Ti (8 GB):
  1. **Echo cancel against everything the laptop plays** (YouTube and Kairo's own voice), not only Kairo.
  2. **Silero VAD** (the neural speech detector already inside faster-whisper) decides "a person is talking"
     and the end of a turn in ~0.4 s, instead of loudness and a fixed 1.2 s wait.
  3. **Whisper large-v3-turbo on the GPU**, multilingual (Hindi + English), with recent words as hints.
  4. **Claude stays the brain**, but ONE warm Claude Code session for the whole call, its answer streamed;
     a **fast lane** answers "pause", "next", "volume up", "full screen" without the AI (harmless tools only).
  5. **Kokoro voice on the GPU**, spoken sentence by sentence while Claude is still writing.
  Then the "Wake up Kairo" wake word opens this call. Built in stages, each measured (time to first word).
- **Other options:** cloud ears and voice (Deepgram + ElevenLabs/Cartesia: most accurate, pay per minute, call
  audio leaves the laptop); a speech-to-speech model (OpenAI Realtime / Gemini Live: fastest, but the brain
  would no longer be Claude, so Kairo's tools, cards and rules would need rebuilding); keep today's voice.
- **Why:** Measured on 2026-11-30: many "questions" were the YouTube video on my speakers ("Please subscribe
  to the channel"); `small.en` ran on the CPU (the GPU lacked NVIDIA's runtime files), English-only, so
  Hinglish became nonsense; the brain took a median 6 s even with no tool (12 s with tools), because it
  restarted Claude Code and 4 tool servers for every question. My choice: local, free, private, Hinglish.
- **Trade-off:** About 3 GB of downloads (NVIDIA runtime, Whisper turbo, Kokoro) and GPU memory while Kairo
  runs. The warm session means a question's id can no longer reach the tool servers through their start-up
  (`--request`), so it must reach them another way. Claude still needs seconds when it uses tools.
- **Stage 2, echo cancel (built 2026-12-01):** Kairo hears its own speakers from the inside (Windows "WASAPI
  loopback", the `soundcard` package) and WebRTC's echo canceller AEC3 (the one in Chrome and Google Meet,
  from LiveKit's `livekit` package, run locally, no network) takes that sound out of every 0.1 s mic piece
  BEFORE Silero and Whisper hear it. Details:
  - **Same moment:** a thread keeps the speakers' last 0.5 s in 10 ms frames; each mic piece takes the
    newest ones, and sound more than 20 ms behind is dropped. Echo reaches the mic 48 ms after the speakers
    play it (measured), so the canceller always gets the speakers' sound before its echo.
  - **Noise suppression off:** with it on, its leftovers looked like speech to Silero (a 9 s false turn).
    High-pass filter on (it also removes the room's hum). Auto gain off.
  - **Never a reason for a call to fail:** no loopback, the package missing, or an error in the sound
    card's thread: the mic goes on raw, as before, and the log says why (once).
  - **Measured live at 60% volume:** the video's echo 21.6 dB quieter. A question asked over the video:
    raw, Whisper wrote the video's words AND the question; echo cancelled, only the question. About 2 ms
    of CPU per 0.1 s. Privacy: the speakers' sound stays in memory (0.5 s), never saved or sent.
  - **Other options:** Speex's echo canceller (older, weaker in double talk), my own adaptive filter in
    NumPy (good to learn, much weaker than AEC3), Windows' own voice-capture echo canceller (COM, only for
    one app's audio, hard to reach from Python); transcribing the speakers too and removing their words
    (slow, and wrong when the video says what I say).
- **One Whisper pass per sentence (2026-12-01):** with the language open (Hindi + English), faster-whisper 1.2.1
  ran Whisper's heavy encoder twice: once to guess the language, once to write. Now Kairo asks for its own
  `multilingual=True` option, which finds the language in the SAME pass that writes, and a thin wrapper on
  Whisper's engine (`_LanguageHeard`) notes which language that was, so "a wild guess is read again as
  English" still works. Same words and same language on every sample; in a call (20 s pauses) 723 ms -> 459 ms.
  Other options: remember the encoder's result for the same sound (tried: never matched, the language guess
  sees one more 10 ms frame than the writing pass); guess the language once per call (wrong when I switch
  language mid-call); English only (drops Hindi, my choice in D-43).
- **Stage 3, the warm brain (built 2026-11-30):** `LiveBrain` (agent/brain.py) starts ONE Claude Code when
  the call starts (`--input-format stream-json --output-format stream-json`), with the same locks as every
  question. Each question is one more JSON line on its input. Details:
  - **How each question's id reaches the servers:** the servers start with `--call <id>` and read the
    current question's id from the call's **board**, a tiny file in `%LOCALAPPDATA%\Kairo\calls`
    (agent/current_question.py) that brain.py rewrites before each question. So cards, the bulk limit
    and the private-data rule still belong to ONE question. If the board cannot be read, the tool refuses
    before doing anything (fail closed). Other options: one id for the whole call (simpler, but the bulk
    limit would count the whole call, and cards would come back with later answers); passing the id
    through the AI (never: the AI could fake it).
  - **The conversation id is chosen by Kairo** (`--session-id <uuid>`), so the servers know it from the
    start; a restart uses `--resume`. Claude Code refuses both mistakes ("already in use", "No conversation
    found"), so Kairo tracks whether a question was ever sent, and once starts anew on "No conversation found".
  - **`--system-prompt-snapshot off`** for calls: Claude Code freezes a conversation's first system prompt,
    so a call after typed chat would have lost the spoken style.
  - **Words before a tool are said at once** ("Let me check your battery."), and they replace the canned
    "One moment". Kairo's voice now queues sentences in order and never cuts its own sentence; only a
    filler gives way. Real streaming of the answer, sentence by sentence, comes with Kokoro (stage 4).
  - **Measured** with the real Claude Code: "Hi Kairo" 4.9 s → 1.2 s; battery 5.4 s → first words 1.0 s,
    answer 2.2 s; disk space → first words 0.9 s, answer 2.1 s. Typed chat still starts a new Claude Code
    per question (an always-running brain for a panel that is idle most of the day was not worth it yet).

### D-42: Chrome must run exactly Kairo's extension version; from 0.5.0 Kairo updates it itself (2026-11-30)
- **Decision:** The extension's hello carries its version; the bridge writes it into its registration file;
  before EVERY command, `browser_bridge.send` compares it with `browser_extension/manifest.json`. The same:
  go on. Older but 0.5.0 or newer: Kairo sends `reload`; the extension answers, then reloads itself from
  this PC (`chrome.runtime.reload()`); Kairo waits up to 15 seconds for the new bridge and sends the command
  there. Older than 0.5.0 (or unknown): nothing is sent, and the answer says exactly what I click, once.
- **Other options:** remember to reload by hand after each change (it failed today: no one noticed for a
  whole call); a warning but go on anyway (a mix fails silently, like today's "paused"); Chrome Web Store
  auto-updates (only for the published extension, and only every few hours).
- **Why:** Today's bug: page.js (read fresh from disk each time) and background.js (loaded once) were from
  different versions, and full screen "failed" with no reason. A version handshake makes a mix impossible.
- **Trade-off:** Every browser tool stops until an extension older than 0.5.0 is reloaded once. The reload
  takes a few seconds the first time after each update, and closes the extension's options page.

### D-41: "Act as a person": Chrome's debugger, optional, for what Chrome lets only a person do (2026-11-30)
- **Changed by D-44:** Chrome never allows `debugger` as optional; it is now Kairo's own switch.
- **Decision:** Chrome lets only a REAL person turn on full screen, start picture-in-picture, or start sound
  on a page nobody clicked ("user activation"), and some buttons ignore clicks made by a script. Kairo's
  clicks come from a script (`isTrusted = false`), so Chrome quietly refused: Kairo clicked YouTube's real
  "Full screen (f)" button twice and nothing happened. Now the extension has an OPTIONAL `debugger`
  permission that I allow once on its options page ("3. Let Kairo act as a person"). Kairo always tries
  the normal way first; only when the page answers "needs a person" does it attach Chrome's debugger to
  that ONE tab for ONE action, then detach at once:
  - **full screen, picture-in-picture, sound:** one moment of "a person just acted" (`Runtime.evaluate`
    of the constant `0` with `userGesture: true`); the page's own code then presses the player's own
    Full screen button (so YouTube keeps its controls), or uses the video itself;
  - **`browser_click(as_person=true)`:** a real mouse click (move, press, release) at the element's middle,
    after page.js checked that nothing covers it (a pop-up on top would get the click instead).
  The same rules as every click: Subscribe still needs a card, Buy is still refused. Also new, without the
  debugger: `browser_media` speed and exit full screen / picture-in-picture, and `browser_scroll`.
- **Other options:** real Windows input from Kairo's Python side (SendInput: moves MY mouse, presses keys
  on whatever window is in front, and a wrong window gets the click; no permission, but riskier);
  keyboard shortcuts like YouTube's F (one site only, and a letter can mean "delete" on another site, like
  Gmail's #); the debugger attached all the time (the bar would never go away, and the page could use the
  "person" moments whenever it liked); leave it to me ("press F").
- **Why:** My choice: "write the capabilities". The debugger is Chrome's own channel for this (test tools
  like Puppeteer use it), its input stays inside that one tab, and I see the bar each time.
- **Trade-off:** The debugger is a powerful permission (the Web Store asks why: `STORE.md` explains), so it
  is optional, used for one action at a time, and only two kinds of commands are ever sent. Chrome's bar
  "Kairo started debugging this browser" flashes during each such action. For the few seconds after a
  "person" moment, the page itself could also use it (for example to open a pop-up), so it is given only
  right before Kairo's own action uses it.

### D-40: Kairo may switch to ANY of my tabs, but reads and acts only in its own (2026-11-30)
- **Decision:** `browser_switch_tab` shows any tab of my Chrome profile, like me pressing Ctrl+Tab:
  "next", "previous", "first", "last", a position ("3"), or words from the tab's name or address
  ("whatsapp"), also in my other Chrome windows. The words are matched inside the extension, so the AI
  never sees the names of my tabs: it hears only the site and the position. Reading, clicking and
  typing stay limited to Kairo's purple group (D-36): a switched-to tab of mine is only shown.
- **Other options:** only Kairo's own tabs (what D-36 had: "switch the tab" did nothing a person would
  call switching); let Kairo also read and act in my own tabs (Gmail, WhatsApp: my most private pages,
  and full of text written by strangers that could try to give orders: a much bigger change, for later).
- **Why:** My choice: "when I say switch the tab, it literally switches, as I do it". Showing a tab
  reads nothing, and I see the result at once.
- **Trade-off:** The AI can test whether a tab with some word is open (a switch succeeds or not). It
  cannot see my tab names or their pages.

### D-39: I see what Kairo does in Chrome, and it controls videos directly (2026-11-30)
- **Decision:** When Kairo reads, clicks, types or plays in one of its tabs, the extension makes that
  tab the one showing and brings Chrome to the front (out of the taskbar if minimized). A new
  `browser_show` tool switches to a Kairo tab ("go to that tab"), and `browser_tabs` says which one
  is showing. A new `browser_media` tool plays, pauses, skips forward or back, restarts and mutes the
  video in a Kairo tab, through the page's own video element, and answers with its state (playing,
  time, length). Both are WRITE, with `dry_run`. `browser_read` became short: one line per element,
  no ads, each link once, same-site links as `/path`, and `find=` for only the matching lines.
  **Every step visible, like a person (same day, my second ask):** Kairo scrolls smoothly to the
  element, puts a purple box around it for about half a second, checks it AGAIN, then clicks; typing
  appears letter by letter (a long text in pieces, at most 1.5 seconds). `browser_search` opens a site
  and types into its search box on screen in one call. And because Windows often refuses a background
  program the front of the screen (it only flashes the taskbar button), Kairo's browser server also
  asks Windows directly after each step (`servers/chrome_window.py`): it finds the Chrome that started
  the profile's bridge, picks the window by the tab's title, and shares the front window's input for a
  moment (AttachThreadInput) to hand Chrome the front.
- **Other options:** keep working in the background (I could not see what happened, and "play this"
  felt broken); click YouTube's own Play button (its name and place change, and it differs per site);
  only the system media key (`media_control`: it cannot skip 30 seconds, and it toggles, so "play"
  could pause); raise Claude Code's tool output limit (every read would still cost 17,000 tokens of
  mostly menus and ads).
- **Why:** My choice: Kairo should work where I can watch it, like a person at my laptop. A video
  element works the same on every site. A short read is faster and cheaper on every question.
- **Trade-off:** Kairo takes the screen when it acts, even while I look at something else, and each
  click or typing takes about one second longer, so I can watch it. Chrome's autoplay rule can refuse
  "play" on a page nobody has clicked; then the AI is told to use the media key, which counts as me. A
  video inside a frame (an embedded player) is not reached. The front-of-screen trick is how Windows
  apps usually do it, but Windows may still refuse if the app in front runs as administrator.

### D-38: Trusted sites and bare home pages need no card, even after private data (2026-11-30)
- **Decision:** Two exceptions to D-37's private-data cards, decided in code (`agent/web_rules.py`):
  1. **Trusted sites:** `TRUSTED_HOSTS` in `config.py` (YouTube, Google Search, Wikipedia), EXACT
     hosts: `www.google.com` is trusted, `mail.google.com` and `docs.google.com` are not. On them Kairo
     opens any address, clicks links to them, and types into a search box without a card, always.
     Reading their pages does not make the chat private. Not trusted: an address there that hides
     another address (`/url`, `/redirect`, `/amp`..., or `://` or `www.` inside, even %-coded twice).
  2. **Bare home pages** of any site (`https://github.com/`): nothing after the name, no port, no IP,
     only the site itself or `www.`. They open without a card, but are NOT remembered as "used", so
     text to that site later still asks.
  Unchanged: send, post, delete, log in, subscribe and submit clicks always need a card; banks,
  buying and secret fields are never allowed (a bank added to the trusted list is still refused).
- **Other options:** everything free (drop the private-data rule: a page could trick Kairo into
  putting my file's text in a link); trusted sites only (opening github.com after any read would
  still ask); trust whole sites like `google.com` (that includes Gmail, Docs, and Apps Script, which
  receives whatever is in the address).
- **Why:** My choice, after a card appeared just to play a song (the conversation had read a YouTube
  page, which made it "private"). The card exists against ONE attack: my private text leaving in an
  address. A search on YouTube or Google stays in my own account; a bare home page carries no text.
- **Trade-off:** A YouTube page shows my subscriptions and history in its side menu, and reading it
  no longer counts as private, so the AI could put those in an address afterwards. A redirect the
  list of paths does not know could still slip through a trusted site. Only I can change the list.

### D-37: The browser's rules: private data, cards, never my passwords, never buying (2026-11-29)
- **Decision:** In my own Chrome (D-36), every action gets one of three answers, decided in Kairo's
  code (`agent/web_rules.py`, `agent/taint.py`, `servers/browser_logic.py`), never by the AI:
  1. **At once:** opening a site, clicking and searching while the conversation has touched nothing
     private.
  2. **A card** (`agent/browser_actions.py`, D-25): after the conversation touched private data, each
     NEW site, an address with text after `?` (it can carry data like typing), and any typed text.
     Always: a click that sends, posts, deletes, logs in, subscribes or submits a form (not a search),
     and Enter outside a search box. The card shows the page, the exact element and the exact text;
     approving asks Chrome again, and a page that changed is never clicked.
  3. **Never:** bank, payment, trading, crypto and password-manager sites (also after a redirect: the
     tab is closed); "Buy", "Pay", "Checkout"; typing into password, OTP, PIN, CVV or card fields;
     local files, `javascript:`, Chrome's own pages, this laptop and my home network.
  "Private data" = reading my files or pictures, or reading ANY page in my Chrome: I may be logged in
  anywhere, and Kairo cannot tell for sure. It is remembered per conversation (each question is linked
  to its chat after the answer); a new chat starts clean. A login, 2FA, captcha or verification:
  `browser_hand_over` makes a "Your turn in Chrome" card; I do it myself, click Approve, and the chat
  tells Kairo to go on. Typed text is never written to the activity log (only its length).
- **Other options:** A card for every new site (safest, but "play a song" would always need one); never
  ask for browsing (a page could trick Kairo into sending my files out: the lethal trifecta); count
  only pages on a list of account sites as private (Kairo cannot know which sites I am logged into).
- **Why:** My choice: free while nothing private is involved, careful as soon as it is. Words on a
  link never count ("Pay Day" is a song, not a payment); only buttons are judged by their words.
- **Trade-off:** After reading any page, typing (even a search) needs a card. The words that make a click
  "sensitive" are a list; a site that names its Send button oddly could slip through, so the AI is also
  told to ask, and the log shows every click.
- **Changed by D-38 (2026-11-30):** trusted sites (YouTube, Google Search, Wikipedia) and bare home pages
  never need the private-data card, and reading a trusted page no longer counts as private.

### D-36: Kairo uses my own Chrome profiles through a Chrome extension and Native Messaging (2026-11-29)
- **Decision:** Kairo works inside my REAL Chrome profiles, the ones I am logged into, through the
  Kairo Chrome extension (`browser_extension/`, Manifest V3), installed in each profile I choose and
  named by me on its options page. Chrome stays open; Kairo picks the profile per task. The pieces:
  extension (`background.js`, `page.js`) ↔ Chrome's **Native Messaging** ↔ Kairo's bridge
  (`servers/browser_host.py`, started BY Chrome) ↔ a private Windows named pipe ↔ `browser_bridge.py`
  ↔ the `kairo-browser` MCP server (8 tools) and Kairo's window (approved cards).
  **Locks, so no other program or website can drive my Chrome through this:** no network port at all;
  Chrome starts the bridge only for the extension with Kairo's ID (`allowed_origins`); the extension
  declares no `externally_connectable`, so web pages and other extensions cannot message it; it acts
  only in tabs of its purple "Kairo" group; the bridge answers only a caller with Kairo's key (in
  AppData) that is also one of Kairo's own programs (browser server, panel or terminal, checked from
  the caller's process); and its element numbers use a random attribute per page, so a page cannot
  plant fake ones. **Web Store ready:** no remote code, the smallest permissions (website access is
  optional and asked once on the options page), icons, a privacy policy and permission reasons
  (`browser_extension/STORE.md`), and `browser_setup --package` builds the zip without the
  development key. This replaces D-30's "Kairo's own browser window" as the main way; that window
  (Playwright, empty profile) becomes stage 2, the fallback when no extension is connected.
- **Other options:** Playwright with a copy of my profile (Chrome 136+ blocks remote debugging on a real
  profile, and copied cookies break); a local WebSocket (my first network port: any program or web
  page could try it, and it needs a token in every profile); Microsoft's Playwright MCP (D-30's reasons).
- **Why:** My choice: Kairo should do things where I already am, logged in, in my own Chrome, and anyone
  who buys Kairo should install it from the Web Store. Native Messaging is Chrome's own safe channel.
- **Trade-off:** One extension per profile, and website access granted once. A program already running as
  me could still harm my PC in other ways (true for any app); what this guarantees is that the bridge
  itself only answers Kairo's own code, which applies all of Kairo's rules. Chrome's permission pop-ups
  (camera, location) are not visible to the extension: Kairo cannot see them, so I answer them myself.

### D-35: Never delete or move the folder an installed app runs from (2026-11-29)
- **Decision:** A fourth guard next to D-27's, `refuse_installed_apps` in `agent/trash.py`, used by
  delete and by move/rename (D-32). It reads Windows' own two lists of installed apps from the registry
  (`agent/installed_apps.py`, read-only): packaged apps (`PackageRootFolder`, which also covers apps
  registered from a folder, like Windows Subsystem for Android on my Desktop) and classic programs
  (`InstallLocation`). A path that IS an app's folder, is inside it, or holds it is refused while
  planning, so no card is made, with the app's real name and "Uninstall it first: Settings → Apps →
  Installed apps → <name> → Uninstall". Junk entries never block everything: a drive root, Windows'
  main folders, Program Files, ProgramData, the Windows folder and AppData never count (one entry on my
  laptop names `C:\Windows\System32`). The lists are kept for 30 s, so a big delete reads them once.
- **Other options:** Leave it to Windows (the old way: I approved, then Windows said only "error 124"
  and the AI guessed "too big"); check only whether the app is RUNNING (it still breaks when it is not);
  let Kairo uninstall apps (much more power: an uninstaller is a program).
- **Why:** My choice. A delete I approve should either work or be refused BEFORE I approve, with a
  reason I can act on. Breaking an installed app is never what "delete that old folder" means.
- **Trade-off:** About 0.2 s more per 1,000 files in a big delete. An app that does not say where it
  lives (no InstallLocation) is not known; Windows still refuses those while they run.

### D-34: Show any folder in File Explorer; open only files that cannot run code (2026-11-29)
- **Decision:** Two WRITE tools in kairo-desktop (`servers/desktop_logic.py`), each with `dry_run`:
  `show_in_explorer(path)` opens File Explorer AT a folder, or at a file's folder with the file
  selected (`explorer.exe /select,"<file>"`); it never opens the file. `open_file(path)` opens a file
  in its usual app, like a double-click, but ONLY from an allow list (`SAFE_TO_OPEN`): documents (.pdf,
  .docx, .xlsx, .pptx, OpenDocument, .txt, .md, .csv), pictures, music and video. Never programs,
  scripts, installers, shortcuts (.lnk, .url), web pages and .svg (they run code in the browser), or
  Office files that can hold macros (.doc, .xls, .ppt, .docm...): for those it says "use
  show_in_explorer", and I open them myself. Both take paths through the READ gate (`check_path`:
  allowed roots, blocked areas such as Kairo itself and secrets, no `:` streams), never a link, and
  the path must exist. No card: nothing on disk changes. Logged like every tool.
- **Other options:** Only show in File Explorer (safest, but "open my resume" would still need me);
  open anything, with a card for programs (an approved program is still a program, and an injected
  "open setup.exe" would reach a card); a block list of bad types (anything new or odd would slip
  through; an allow list fails closed).
- **Why:** My choice. Real use: Kairo found the right folder but could only say "click Desktop on the
  left, then find the folder near the bottom". A personal assistant should show me the exact place.
  Opening a PDF or a picture cannot run code; opening a program can.
- **Trade-off:** Old Office files (.doc, .xls) and web pages do not open directly. A document can still
  carry an exploit for its reader app; Windows' own protections (Protected View) stay on.

### D-33: desktop_server: open apps from a fixed list, volume, media keys, lock (2026-11-28)
- **Decision:** A third MCP server, `kairo-desktop` (`servers/desktop_server.py` + `desktop_logic.py`),
  with four WRITE tools, each with `dry_run`: `open_app(name)`, `set_volume(level)`,
  `media_control(action)` (play_pause, next, previous, stop) and `lock_screen()`. `open_app` only
  knows the names in `config.py`'s `APPS` (29 apps I chose, in four groups) and starts the app by its
  Windows app ID (`explorer.exe shell:AppsFolder\<AppID>`, like the Start menu): never a path, a
  command or a shell. The volume uses `pycaw` (Windows' audio API) in a fresh thread, because Windows'
  audio (COM) must be set up in the thread that uses it and MCP runs tools in worker threads. Media
  keys are real key presses (`keybd_event`), so they work for any player. The parts that touch Windows
  are four tiny functions that `tests/conftest.py` replaces, so tests never open apps, change my
  volume, press keys or lock my laptop. One plan change: `media_play_pause` became `media_control`
  (one general tool, D-10).
- **Other options:** `os.startfile` or a list of .exe paths (paths change with updates, and a path is
  one step from "run anything"); changing the volume with volume-key presses (no exact level, and no
  "before" number to set it back); one tool per media key.
- **Why:** Use case U9 ("open VS Code and play my music"). A fixed list in a file only I can edit
  means a prompt injection can at most open an app I chose. The answer gives `volume_before`, so the
  AI can set it back: that is this server's undo.
- **Trade-off:** A new app needs one line in `config.py` (its ID from `Get-StartApps`). No undo
  journal for desktop changes (there is nothing to put back for an opened app or a pressed key).

### D-32: Move, rename and new folders: at once on my Desktop, else ONE card; the bulk limit; undo any change (2026-11-28)
- **Decision:** Three WRITE tools in kairo-files: `move_files(moves, create_folders, dry_run)` (a list
  of {path, to}, so a whole "organize by type" is ONE call), `rename_file` and `create_folder`. The
  logic is in `agent/moves.py`. Every call is PLANNED in full first and changes nothing, so one bad
  item means nothing happens at all. Then:
  1. At once, without asking: every path is on my Desktop or in the sandbox (`WRITE_ROOTS`, D-27),
     and the question stays within the **bulk limit**: at most `BULK_LIMIT` (20) changes without asking.
  2. Otherwise ONE approval card with the full plan (new folders, then every move grouped by where
     it comes from and goes to). With my OK it may reach anywhere delete can (the approval zone).
  The bulk count is kept in the undo journal per question (a new `request` column), so a new server
  process for the same question still sees it. Each move, rename and new folder is one change (one
  journal row). Never overwrites: a taken name becomes "a (1).txt"; a rename to a taken name is
  refused; just before each move Kairo checks again that the new name is still free. The same guards
  as delete (never a link, a whole drive, Windows' main folders themselves, system files, anything
  holding Kairo), made public in `trash.py` with a verb, so the message says "move", not "delete".
  Undo moved to `agent/undo.py` and works for every change by its number: a delete comes back from
  the Recycle Bin, a move or rename goes back, a new folder is removed only while it is empty (undo
  never deletes my files); a whole approval is undone newest first. The tool `undo_delete` became
  `undo_change`.
- **Other options:** Refuse moves outside the Desktop (safer, but "organize my Downloads", U1, would
  not work); one card per call (a big task would mean many cards, the D-28 lesson); count the bulk
  limit in the server's memory (a restarted server would forget it); count files inside moved folders
  (moving one folder is one change, and one undo).
- **Why:** My choice: moving files anywhere is useful, but outside my Desktop I want to see the list
  first. The bulk limit stops a confused or tricked AI from quietly rearranging my whole Desktop.
- **Trade-off:** Creating a single folder in Downloads needs a card. A task over 20 changes needs a
  card even on the Desktop. Moving to another drive copies first (slow for big folders).

### D-31: The kill switch latches, like an emergency-stop button (2026-11-28)
- **Decision:** One press stops everything, and Kairo STAYS stopped until I press Resume (my choice).
  The switch is one small file, `%LOCALAPPDATA%\Kairo\stop.json` (`agent/killswitch.py`), so every
  Kairo process sees it: the panel, the terminal, every MCP server. One rule, checked everywhere:
  **nothing new starts while stopped, and nothing that began before the latest stop may go on**, even
  after Resume. So: the brain checks it 4 times a second while Claude answers, and kills Claude Code
  with everything it started (its MCP servers: the whole process tree, with `psutil`); every tool of
  every server refuses (`tool_runner.py`, logged as "stopped"); a server that started before the stop
  refuses forever (it belongs to a stopped question); approval cards made before the stop are
  cancelled and can never be approved; a big approved delete or move stops between groups. Ways to
  press it: `Ctrl+Alt+K` from anywhere (Windows' RegisterHotKey, while the desktop app runs; set in
  `config.py`), the Stop button in the panel (it then says Resume), Ctrl+C while Kairo answers in the
  terminal, or typing `stop`. Resume: the button, or typing `resume`. No MCP tool can stop or resume,
  and the stop file is in AppData, which Kairo's tools can never open. Also fixed on the way: a timeout
  or Ctrl+C used to leave Claude Code running; now any end of an answer kills the whole family.
- **Other options:** "Stop now, then ready again" (simpler, but anything that starts a moment later,
  like a scheduled task in Phase 6, would not be blocked); killing only the brain (a stray server or a
  half-done approved job would go on); a flag in memory (the terminal and the panel are separate
  processes).
- **Why:** Safety engineering: an emergency stop must latch, and starting again must be a separate,
  deliberate act (the idea behind ISO 13850). A file is the simplest thing every process can see.
  "Began before the latest stop" handles the hard case: a quick Stop-then-Resume must still end the
  old work.
- **Trade-off:** One extra click (Resume) after every stop. A stop takes up to 0.25 s to reach a running
  answer. Tool calls that already finished are not undone by the stop (they are in the undo journal).
  "Kairo stop" by voice and `/stop` on Telegram come with Phases 7 and 6.

### D-30: The browser will be our own MCP server on the Playwright library (2026-11-28)
- **Decision:** For Phase 10 (build order step 7), Kairo gets its own `browser_server` (stdio),
  built on the Playwright Python LIBRARY, the same engine Microsoft's Playwright MCP uses. Every
  open, click, type and submit goes through Kairo's rules: its own browser profile with no saved
  logins, blocked bank and payment sites, the URL rule (only URLs I typed, from search results,
  or links on a page already open), submit/post/log in as DANGEROUS approval tickets (D-25) with
  a screenshot on the card, the activity log, and the same picture cleaning as `view_image` (D-29)
  for screenshots. This replaces "borrow Playwright MCP" in D-10. Microsoft's Playwright MCP may
  still be tried at my desk, in Claude Code, to learn how it works; never inside Kairo.
- **Other options:** Microsoft's ready-made Playwright MCP inside Kairo (`npx @playwright/mcp`:
  fast to start and very capable); try the ready-made one first and build later.
- **Why:** My choice. Kairo's safety lives in its own code. A ready-made server is a black box
  to it: it can open any URL (a page could hide my data in a link it makes Kairo open), click
  Submit with no approval ticket, and its calls never reach Kairo's log or panel. Browser + my
  files + the web is the "lethal trifecta" (PROJECT_PLAN section 7), so this is where Kairo
  needs its strictest rules, not someone else's.
- **Trade-off:** More work than one `npx` line, and fewer abilities at first (no file uploads,
  no tabs). I can copy good ideas from Playwright MCP, like reading a page as an accessibility
  snapshot instead of pixels.

### D-29: Kairo can see pictures; secrets in them are covered on the laptop first (2026-11-28)
- **Decision:** A new READ tool, `view_image` (kairo-files), sends a picture to the brain as an
  MCP image. Before it leaves the laptop, `servers/image_logic.py`: (1) turns it upright (EXIF
  orientation); (2) reads its words with Windows' built-in OCR (`Windows.Media.Ocr` through
  `pywinrt`), on a sharp copy of up to 4000 px; (3) shrinks it to 1568 px on the long side;
  (4) covers every word that is part of a secret with a SOLID black box, using the same patterns
  as `read_file` (moved to `servers/secret_text.py`) plus a "looks like a key" rule (24+
  characters with letters and digits and none of `. : \`); (5) saves only the pixels as a new
  JPEG, so EXIF (GPS position, camera), comments and colour profiles stay behind. The words are
  returned too (`text_in_image`, secrets replaced). If Windows OCR is missing, the picture is
  refused: fail closed. Types: .jpg .jpeg .png .gif (first frame) .webp .bmp .tif .tiff;
  max 80 megapixels and 20 MB. The log says only the sizes and how many words were covered.
- **Other options:** A local vision model in Ollama (qwen2.5vl, ~6 GB) that describes the picture,
  so only text leaves (private, but slower and weaker, and a download my network may block);
  both, chosen per question; send pictures with no secret check (breaks the D-20 promise);
  refuse any picture with a secret (simpler, but then I cannot ask about the rest of it);
  blur instead of solid boxes (blurred text can sometimes be read back); OCR the shrunk copy
  (the brain reads small text better than Windows OCR, so a secret could slip through).
- **Why:** My choice: the cloud brain is far better at photos, charts, handwriting and
  screenshots, and costs nothing extra on my Pro plan. D-20 promised that secrets inside files
  never reach the cloud; local OCR keeps that promise for pictures. Windows' OCR is built in,
  fast (0.1-0.3 s) and needs no download. The same module will clean screenshots in Phase 10.
- **Trade-off:** The picture itself leaves the laptop (faces, places, documents), like file text
  already does. OCR can miss a secret it cannot read (handwriting, a strange font, rotated text),
  and the "looks like a key" rule sometimes covers a harmless long code. HEIC (iPhone) photos and
  scanned PDFs cannot be seen yet. 1568 px uses about 1,600 tokens per picture; newer models
  could take 2576 px, at about 3x the cost.

### D-28: Big deletes are ONE approval, chosen by a rule (2026-11-27)
- **Decision:** A new DANGEROUS tool, `delete_matching(folder, name_contains, extension,
  older_than_days, keep_newest, include_subfolders)`. Kairo's code picks the files, not the AI,
  and makes ONE ticket for up to 20,000 files (`MAX_ITEMS`). The ticket stores the exact list,
  so a screenshot taken after I was asked is never touched. The card shows the rule, the files
  kept (by name), what was skipped (system files like desktop.ini), the total, and every file on
  one line, grouped by folder. The AI hears counts and 10 examples, never thousands of paths.
  Undo can put back everything one approval deleted (`undo_delete(approval=N)`): each journal row
  now remembers its approval. Doing it fast: the Recycle Bin gets 500 items per Windows call (like
  selecting them all in File Explorer), Kairo looks in the bin once per group and reads its info
  files 16 at a time, and the journal writes all rows in one go. A group bigger than the Recycle
  Bin itself is refused, because Windows would silently erase the oldest part of it.
- **Other options:** Raise the 100-item limit (the AI would still have to type every path, and
  search_files only gives 200 names); one approval per folder; a "trust me" mode with no card.
- **Why:** Real use: cleaning 3,900 old screenshots needed 39 approvals in a row. One rule that I
  read once is both safer (I check one clear card, not 39) and what I actually want.
- **Trade-off:** A long card. In the terminal the first 40 lines show, and `list` shows all.
  Windows itself needs about 15 ms per file to recycle, so 3,900 files take about a minute.

### D-27: Two zones: delete anywhere with my approval, change freely only on the Desktop (2026-11-27)
- **Decision:** Kairo's permissions are two zones in `config.py`:
  1. `APPROVAL_ROOTS` = everywhere READ can look (C:\ and D:\ minus the blocked areas): DANGEROUS
     actions like delete, which ask me EVERY time with the exact plan (D-25).
  2. `WRITE_ROOTS` = the sandbox and my Desktop (D-26): WRITE tools that will change things
     WITHOUT asking (move, rename, create folder; logged and undoable).
  Because delete can now reach my whole PC, `agent/trash.py` adds guards: never a whole drive;
  never one of Windows' main folders itself (home, Desktop, Documents, Downloads, Pictures,
  Music, Videos, OneDrive), asked from Windows itself (SHGetKnownFolderPath), because my
  Pictures and Music really live inside OneDrive; what is INSIDE them is fine. Never a file
  Windows marks as "system" (desktop.ini, pagefile.sys). Never a folder that holds part of
  Kairo or a folder I put in `EXTRA_BLOCKED`. Never a link (symlink or junction, like "My Music"
  inside Documents): paths are followed to where they point, so deleting a link would delete
  the folder it points to. And when the Recycle Bin cannot keep an item from
  another drive, the copy into Kairo's trash on C: is refused if it would leave less than 2 GB free.
  Undo stays WRITE (no approval): it only puts back what I approved deleting, to the same place.
- **Other options:** One zone for both (then move and rename would change my whole PC without
  asking); keep delete on the Desktop only (safe, but not the assistant I want); protect main
  folders by name only (would have missed my OneDrive Pictures and Music).
- **Why:** My choice: Kairo should be able to clean up anything on my PC, but only with my
  permission. The more Kairo can reach, the stricter the rules around it.
- **Trade-off:** One careless click can now move real files from anywhere (they stay
  restorable in the Recycle Bin, or for 24 hours in Kairo's trash). Measuring a huge folder for
  the card can take a few seconds. Folders I never want touched go in `EXTRA_BLOCKED`.

### D-26: Kairo may change my Desktop too, never anything that holds Kairo (2026-11-27)
- **Decision:** `WRITE_ROOTS` = the sandbox and my Desktop (`Path.home() / "Desktop"`). The
  sandbox stays first, so relative paths still mean the sandbox. D-16's condition is met: the
  undo journal (D-24), the activity log and approval tickets (D-25) all exist. Kairo's own folder
  sits on my Desktop, so delete also refuses any folder that HOLDS part of Kairo (its code and
  rules, or its data in AppData), on top of the protected zone (D-14) and "never a whole allowed
  folder" (so never the whole Desktop). The brain's and the server's instructions now read the
  places from `config.py`, so they can never go stale.
- **Other options:** Downloads first (my suggestion); my whole home folder; keep sandbox-only.
- **Why:** My choice: I want Kairo to clean up my real Desktop. Every delete still needs my
  click on a card that shows the full paths, and goes to the Recycle Bin.
- **Trade-off:** A careless approval now moves real files (they can still be restored). The
  WRITE tools still to come (move, rename, create folder) will work on my Desktop WITHOUT asking
  (logged and undoable), so the bulk limit must be built before or with them.

### D-25: Approval tickets: the AI asks, I decide in Kairo's window, Kairo runs it (2026-11-26)
- **Decision:** A DANGEROUS tool never acts. `delete_files` makes the exact plan with a dry
  run and stores it as a ticket in `%LOCALAPPDATA%\Kairo\approvals.db` (AppData: Kairo's
  tools can never open it). The answer comes back with its tickets: each question gets an
  id that its MCP servers receive (`--request <id>`), so each window shows only its own.
  The panel shows a card, and the terminal a box, built FROM THE TICKET, never from the AI's
  words. Only my click on Approve or my typed "yes" decides; there is no MCP tool to approve.
  Then Kairo's window (not the AI, not the MCP server) runs it, but only if the ticket is
  still waiting (it works once, even with a double click or two windows), is under 10 minutes
  old (`APPROVAL_MINUTES`), and a fresh dry run gives exactly the same plan (if the file grew,
  or a folder got a new file, nothing runs and Kairo must ask again). My decision reaches the
  AI as a note before my next question ("[Kairo: approval 3 ...: Approved and done ...]").
  I can approve in the panel too (my choice), with three guards: the card only shows the
  ticket's plan, Approve works only after 1 second, and its buttons never take keyboard
  focus (Enter can never approve). In a call, the card shows under the orb; saying "yes"
  never approves (anyone, or Kairo's own echo, could say it). Undo is WRITE: it only
  reverses Kairo's own change, by number, and never overwrites. A new DANGEROUS action
  (send an email, close a program) is one more entry in `ACTIONS`: prepare, run, describe, outcome.
- **Other options:** Claude Code's `--permission-prompt-tool` (the answer waits mid-way for
  my click: natural, but it ties safety to one brain, keeps Claude running while I decide,
  and hits the 5-minute brain timeout); letting the AI pass on my "yes" from the chat (the
  AI could be tricked into saying it); terminal only (safest, but slow when I use the panel
  or a call).
- **Why:** The approval never travels through the model, so no prompt injection can approve
  anything. It works the same for any brain (Claude Code now, my own loop later) and any
  window (Telegram later). Re-checking the plan at approval time stops "approve now, run
  something different later" (a time-of-check to time-of-use gap).
- **Trade-off:** The AI hears the result only at my next question, not in the same answer.
  One more small database. A ticket waits for me at the panel or terminal and expires after
  10 minutes. Voice approval with my PIN still comes later (Phase 7).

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
  cannot approve DANGEROUS actions. (Update: since D-25 it can, only through a
  ticket's card.)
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
