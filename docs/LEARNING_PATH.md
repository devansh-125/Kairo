# Learning Path — From Zero to Startup-Ready Agent Engineer

Every module follows the same 5 steps:

1. **Learn**: read and understand the concepts
2. **Practice**: Claude builds a small throwaway exercise in `playground/`
   (not the real project). I study it, then change one small thing
   and predict what will happen before I run it.
3. **Build**: the real part of Kairo
4. **Test**: write test cases, test by hand, then automate
5. **Check yourself**: answer the questions out loud, in English, without notes.
   If you can't answer one, you are not done with the module.

Rule: never start the Build step until you finish Practice.
Rule: commit after every small working step.

Which module belongs to which phase: see the table in PROJECT_PLAN.md, section 8.

How to learn with Claude Code (copy these prompts):
- "Teach me <concept> in simple English with a tiny example. Then ask me 3 questions to check I understood."
- "Explain this file line by line in simple English, then ask me 2 questions to check I understood."
- "I changed <this>. I predict <that> will happen. Was I right? Explain why."
- "Use Context7 to get the latest docs for <library> and explain the part I need."

---

## Module 0 — Foundations (Week 1)

**Learn**
- Git: commit, branch, merge, pull request, .gitignore
- Terminal: paths, environment variables, PATH
- Python project tools: uv, virtual environments, pyproject.toml
- Python: type hints, dataclasses, exceptions, `pathlib`

**Practice** (Claude builds, you study)
- Make a branch, change a file, open a PR on your own repo, merge it.
  Claude explains each git command, and you run the commands yourself.
- Claude builds `playground/list_files.py`: it lists all files in a folder
  with their sizes, using `pathlib`. You study every line.
- **Change and predict:** change the folder path to one that does not exist.
  Predict the exact message before you run it.

**Build**
- Project setup, folder structure, `config.py` with `ALLOWED_ROOTS = [sandbox]`.

**Check yourself**
- What is the difference between a commit and a push?
- Why do we use a virtual environment?
- What does `.gitignore` do, and why must `.env` be in it?
- Where is the root folder of your git repo, and how do you check it?
  (`git rev-parse --show-toplevel`) Why is a repo in your home folder dangerous?

---

## Module 1 — How LLMs work, for builders (Week 2)

**Learn**
- Tokens, context window, cost per token
- System prompt vs user message vs assistant message
- Temperature, and why output is non-deterministic
- Structured output: asking the model for JSON
- Hallucination: why it happens and how to reduce it

**Practice** (Claude builds, you study)
- Get a free-tier API key from any model provider (check current free options).
- Claude builds a 20-line Python script that sends a message and prints the reply.
- Claude adds JSON output parsed with `json.loads`, then breaks it on purpose.
  You study the error.
- **Change and predict:** change the temperature from 0 to 1 and run the same
  prompt 3 times. Predict whether the 3 answers will be the same.

**Check yourself**
- What is a token? Why does a long conversation cost more?
- Why can the same prompt give two different answers?
- Why is JSON output useful for programs?

---

## Module 2 — Tool calling from scratch (Week 2–3)

This is THE core idea of agents. Learn it without any framework.

**Learn**
- What tool calling (function calling) is
- Tool definition = name + description + JSON schema of inputs
- The cycle: model asks for a tool → YOUR code runs it → you send the result back
- The model never runs code itself. Your program does.

**Practice** (Claude builds, you study)
- Claude builds a tiny agent with 2 fake tools: `add(a, b)` and `get_time()`.
- Ask: "What is 25 + 17, and what time is it?" Watch the model call both tools.
- The script prints every message in the conversation so you SEE the cycle.
- **Change and predict:** change the description of `add` to "Multiplies two
  numbers". Predict what answer the model will give for 25 + 17.

**Check yourself**
- Who executes the tool: the model or your code? Why does this matter for safety?
- Why are tool descriptions so important?
- What happens if a tool throws an error?

---

## Module 3 — MCP: building tools properly (Weeks 3–5)

**Learn**
- Why MCP exists: one standard way to give tools to ANY AI client
- Client vs server; tools vs resources vs prompts
- Transports: stdio (local) vs HTTP (remote)
- The MCP Inspector for manual testing
- Tool annotations (`readOnlyHint`, `destructiveHint`): hints that tell the
  client what a tool does. They are hints, not security.
- **Tool design principles:**
  - One clear job per tool
  - Clear names (`move_file`, not `do_file_stuff`)
  - Descriptions written for the model: what it does, when to use it
  - Helpful error messages ("File not found: a.txt. Did you mean a.TXT?")
  - Return short, useful output (large output wastes tokens)
  - `dry_run` for anything that changes things
  - Logic in plain functions, the MCP tool is a thin wrapper (easy to test)

**Practice** (Claude builds, you study)
- Claude builds a "hello" MCP server with one tool: `greet(name)`.
- Open it in the MCP Inspector. Call it by hand.
- Connect it to Claude Code and ask Claude to use it.
- Claude explains one of Kairo's own MCP servers (`system_server`) line by line, then you explain it back.
- **Change and predict:** change the type hint of `name` from `str` to `int`.
  Predict what the MCP Inspector will show for the input, then check.

**Build** (one tool at a time, test cases FIRST in TEST_CASES.md)
1. A shared path safety check (test cases PS-01 to PS-09). Every file tool uses it.
2. `files_server`: `list_folder` → `file_info` → `search_files` → `move_file`
3. `system_server`: `cpu_memory_usage` → `disk_space` → `top_processes` → `battery`
4. `desktop_server`: `open_app` (fixed list of apps) → `set_volume` → `media_play_pause` → `lock_screen`
5. ~~Clean up `bank_server`~~ Dropped: my bank server stays outside Kairo (D-53)
6. Start `evals/real_requests.md`: write down every real request you give Kairo.

All servers use stdio only. Never open a network port.

**Check yourself**
- What problem does MCP solve? What did people do before it?
- stdio vs HTTP transport: when would you use each?
- How did you stop `move_file` from touching files outside the sandbox?
- Show one tool description and explain why it is written that way.

---

## Module 4 — Testing (Weeks 4–5, alongside Module 3)

**Learn**
- Manual testing: test case tables, edge cases, exploratory testing
- pytest: test functions, `assert`, fixtures, `tmp_path`, `parametrize`
- Unit vs integration vs end-to-end tests
- The testing pyramid
- Mocking: replacing a slow or random part with a fake one
- Property-based testing with Hypothesis: the computer invents many inputs for you
- Linting (ruff) and type checking (pyright or mypy)

**Practice** (Claude builds, you study)
- Claude writes 5 pytest tests for a simple function, including edge cases.
- Claude uses `tmp_path` to create fake files in a temporary folder.
- Claude uses `parametrize` to run one test with 6 different inputs.
- Claude writes one Hypothesis test: for any input string, a function never crashes.
- **Change and predict:** change one expected number in a test so it is wrong.
  Predict exactly what pytest will print before you run it.

**Build**
- Turn every manual test case for your tools into pytest tests.
- One Hypothesis test for the path safety check: random paths never escape the sandbox.
- Add GitHub Actions (Windows runner) so tests, ruff and the type checker
  run on every push.

**Check yourself**
- Why test edge cases more than the happy case?
- What is mocking, and why do we mock the AI model?
- What does a red cross on GitHub Actions mean, and what do you do next?
- What kind of bug can a property-based test find that a normal test misses?

---

## Module 5 — The agent loop (Weeks 6–7)

**Learn**
- The agent loop: think → act (tool) → observe → repeat
- Stop conditions: task done, step limit, token budget, error limit
- Errors: retry once, then report clearly
- Logging every step (you will need it for debugging)
- Plan first, then act: the model writes a numbered plan, you approve it
- Cost cap: count the money each model call costs, stop at a daily limit
- MCP client: how your code connects to your MCP servers
- Read: Anthropic's article "Building effective agents"
  (workflows vs agents, and why simple is often better)

**Practice** (Claude builds, you study)
- Claude extends the Module 2 mini agent: a step limit and a log of every step.
- **Change and predict:** set the step limit to 1 and ask a question that needs
  two tools. Predict where it stops and what message it prints.

**Build**
- `agent/loop.py`: connects to your MCP servers as a client, runs the loop.
- `agent/logger.py`: writes every step to a log file.
- `agent/model.py`: one small interface for the model, so you can switch
  providers and use a fake model in tests.
- `agent/planner.py`: plan first, then act, for big tasks.
- Daily cost cap.
- Use cases U1, U4, U9 working from the terminal (U3 was dropped: no bank server, D-53).
- Run 10 requests from `evals/real_requests.md` as your first small eval.

**Check yourself**
- Draw the agent loop from memory.
- What happens if the model keeps calling the same tool forever?
- When is a simple fixed workflow better than an autonomous agent?
- Why does the model sit behind an interface? What does that give your tests?

---

## Module 6 — Safety (Week 8)

**Learn**
- Least privilege: give only the access that is needed
- Permission levels and human-in-the-loop approval
- Prompt injection: direct and indirect (hidden in files, emails, websites)
- The "lethal trifecta": private data + untrusted content + a way to send
  data out. When an agent has all three, a hidden instruction can steal data.
- Sandboxing and undo (trash folder instead of delete, undo journal for every WRITE)
- Self-protection: why an agent must never be able to change its own rules
- Kill switch and bulk limits
- Storing secrets safely: Windows Credential Manager and the `keyring` library
- Audit logs
- Case study: read about the security problems of popular personal agents

**Build**
- `agent/safety.py`: permission levels, approval prompt (shows the dry_run
  result), audit log, undo journal, bulk limit (more than 20 files needs approval).
- Kairo's own code, config and logs are never inside `ALLOWED_ROOTS`.
- `agent/killswitch.py`: a hotkey that stops everything at once.
- Move secrets to Windows Credential Manager.
- Safety test cases S-01 to S-13, then more of your own.

**Check yourself**
- Explain prompt injection to a non-technical friend.
- Why is "the model is smart, it won't do bad things" NOT a safety plan?
- Show how your system stops a dangerous action.
- What is the lethal trifecta? Which parts of Kairo create it?
- What could an attacker do if Kairo could edit its own `config.py`?

---

## Module 7 — Context and memory (Weeks 9–10)

**Learn**
- Context engineering: what to put in the context window, and what to leave out
- Short-term memory (conversation) vs long-term memory (stored facts)
- Summarizing old conversation to save tokens
- Embeddings: turning text into numbers so you can search by meaning
- RAG: retrieve relevant info, then give it to the model

**Practice** (Claude builds, you study)
- Claude embeds 20 sentences, then searches "something about money".
  You study which ones come back and why.
- **Change and predict:** change the search to "food". Predict the top 3
  sentences before you run it.

**Build**
- `agent/memory.py`: SQLite store for facts and file summaries, with embedding search.
- `agent/profile.py`: my personal profile (name, routines, favourite folders
  and apps). I can see it, edit it, and say "forget that".
- Use case U2: "the PDF about DBMS from last week".

**Check yourself**
- What is an embedding? Why is meaning-search better than keyword-search here?
- What should an agent remember, and what should it forget?
- What is RAG, in 2 sentences?

---

## Module 8 — Evals and observability (Week 11)

**Learn**
- Why agents need evals (non-deterministic behaviour)
- Building an eval set: realistic tasks + how to check success
- Automatic checks vs LLM-as-judge vs human review
- Metrics: success rate, steps, cost, latency
- Regression: a change that makes the score worse
- Tracing: seeing every step of one run

**Build**
- `evals/tasks.yaml` with 30–50 tasks (start from `evals/real_requests.md`),
  `evals/run_evals.py` running each 3 times.
- A results table in the README.

**Check yourself**
- Why is one successful demo not proof that an agent works?
- What is LLM-as-judge, and what is its weakness?
- Your success rate dropped from 86% to 70%. How do you find out why?

---

## Module 9 — Always-on: async, scheduling, events, phone (Weeks 12–14)

**Learn**
- `asyncio` basics: doing several things at once
- Scheduled jobs (cron-style), file watchers, event-driven design
- Running in the background: start at login, restart after a crash, tray icon
- Telegram bot API, and restricting access to your own user ID
- Proactive alerts: when to speak up, quiet hours, limits per hour
- Windows pop-up notifications
- Google Calendar and Gmail APIs, and OAuth login
- Offline mode: falling back to a local model

**Build**
- Background process with a tray icon (`interfaces/tray.py`).
- Telegram interface with `/stop`, morning summary (U5), Downloads folder watcher.
- `agent/alerts.py` and `interfaces/notifications.py`: proactive alerts (U8).
- `calendar_server` and `email_server`: read is READ, draft is WRITE,
  send or accept is DANGEROUS (U10).
- Offline mode for simple commands.

**Check yourself**
- What is the difference between a request-driven and an event-driven agent?
- How do you stop strangers from using your Telegram bot?
- How do you make sure proactive alerts help and don't annoy?
- Why is email content dangerous for an agent?

---

## Module 10 — Voice: "Hey Kairo" (Weeks 15–16)

**Learn**
- Audio basics: sample rate, chunks, streaming
- Wake word detection, VAD, speech-to-text, text-to-speech
- Latency: measuring each step, streaming answers
- Barge-in: stop talking when the user interrupts
- Privacy of an always-on microphone
- Hashing a secret (why you store a hash, not the PIN itself)

**Build**
- Week 1: push-to-talk. Week 2: wake word + VAD, barge-in, "Kairo stop".
  Week 3: voice approval with my secret PIN, tests and tuning.
- Voice approval: Kairo asks for two random digits of my PIN, and locks
  after 3 wrong answers.

**Check yourself**
- Walk through the 5 steps of the voice pipeline.
- How do you measure false wake-ups and missed wake-ups?
- Why does Kairo ask for random digits instead of the full PIN?
- Why can the PIN be changed only from the terminal, never by voice?

---

## Module 11 — Frameworks and multi-agent (Week 17)

Only now, after building everything yourself.

**Learn**
- Subagents and orchestration: when splitting work helps, and when it doesn't
- Look at 1–2 popular agent frameworks/SDKs. Rebuild one small feature with one.
- Read parts of the source code of an open-source agent (e.g. Hermes Agent).

**Check yourself**
- What does a framework do for you? What does it hide from you?
- When would you NOT use multiple agents?

---

## Module 12 — Ship it (Weeks 18–19)

**Learn**
- Packaging (pyproject, PyPI), Docker basics, CI/CD
- Cost control: caching, cheaper models for easy steps (model routing)
- Writing a great README, a demo video, a short technical blog post

**Build**
- Installable package, polished README with architecture diagram and eval results.
- Decide: keep it private, or make it public (open source).

**Check yourself**
- Explain your whole system in 2 minutes, top layer to bottom layer.
- Explain how you tested it, bottom layer to top layer.
- Tell your best failure story from DEVLOG.md.

---

## "Startup-ready" checklist

You are ready to join an agent startup when you can, without help:
- [ ] Build an MCP server with good tool design and tests
- [ ] Write an agent loop from scratch and explain every line
- [ ] Find and fix a bug using logs and traces
- [ ] Explain and defend against prompt injection
- [ ] Build an eval set and use it to compare two versions
- [ ] Explain context, memory, and RAG trade-offs
- [ ] Use Git, PRs, and CI like a team member
- [ ] Read someone else's agent codebase and explain how it works
- [ ] Explain your project clearly in English, in 2 minutes
