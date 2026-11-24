# Dev Log

Write 5–8 simple English sentences each day you work.
What I did. What broke. What I learned. What is next.

---

## 2026-11-19
- Planned the project: a personal PC agent with MCP servers.
- Wrote CLAUDE.md, PROJECT_PLAN.md, TEST_CASES.md and DECISIONS.md.
- Next: set up the repo and write test cases for the files server.

## 2026-11-22 to 2026-11-24
- Built the path safety check, files_server (3 READ tools), Kairo's brain and
  its terminal front door. Widened READ access to the whole PC minus blocked areas.
- **Bug: backslashes eaten by the shell.** The first path_safety.py was written
  through a shell command that turned `\\` into `\`. The check for `C:notes.txt`
  then refused every normal `C:\` path too. Most answers still said "Refused",
  but for the wrong reason. Manual testing caught it. Lesson: a test must check
  WHY something was refused, not only that it was. Every refusal test now
  checks the reason.
- **"Break it on purpose" check.** I removed `resolve()` for a moment: 4 tests
  turned red (`..` tricks, the junction, the config trick). This proved the tests
  really guard the most important line.
- **Gap: a list of secret names always misses some.** My first secret list had
  `.ssh` and `.aws`. Listing my real home folder showed `.kaggle`, `.codex`,
  `.gemini` and `.config`, which hold API keys and tokens. Fix: block every
  hidden `.` item at the top of my home folder as a rule (D-16).
- **Bug: the model guessed when my tool hid the number.** I asked "how many
  screenshots do I have?". search_files only returned 200 names and said
  "there are more", so Claude searched month by month and guessed "maybe
  1,500". The real number was 4,106. Fix: the tool now counts every match
  (`total_found`) but still returns only 200 names. Lesson: give the model
  summary numbers; when a tool hides data, the model guesses confidently.
- **Bug: `kairo` ran an old leftover.** An old `kairo.exe` from `uv init` was
  still in `.venv`. Removed it with `uv pip uninstall kairo`. In PowerShell the
  command is `.\kairo`.
- Next: activity log and dashboard v1, then the first WRITE tools.
