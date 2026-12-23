# Zen Harness — to-do

Items the user has queued for later. Newest first.

## Test and optimize the harness; it may be over-fitted to Bonsai 2 app builds (queued 2026-12-22; not started)

The user's concern: the agent's rules were tuned while Ternary Bonsai 2 built apps, and may now cost time or quality on
other models and other kinds of work.

**Evidence so far** (Qwen4-35B-A3B on the Linux server, two small tasks, so a lead and not a measurement):

- A two-line bug fix in a 3-file project was done and its tests passed. The final answer was then sent back with "build
  deliverables missing", asking for a README and a test file. `_build_deliverables_missing` (agentic.py) treats any folder
  where code was edited as a new software build.
- A one-file command-line program with 9 passing tests was sent back twice ("software not behaviour-tested", "build
  deliverables missing"). 271 s in all, about 7 model turns.
- agentic.py has 31 places that withdraw an answer already written. Many rules name one run as their reason (bonsai1, 2, 8,
  9, "a 35B").
- `THINK_BUDGET_MESSAGE` cut Qwen4's thinking off in the middle of a sentence on several turns.

**Plan**

1. Fixed task set, not only app builds: bug fix, small edit, new small program, larger app, question about a codebase,
   research, data and documents, server administration. Reuse evals/ (battery, standard, agent_eval) where they fit.
2. Models: Bonsai 2 27B, Bonsai 2.5 27B, Qwen4-35B-A3B, one small model (9B or 4B). Several runs each; results vary.
3. Record per run: solved or not (checked by code, not by the model), time, model turns, tokens, answers withdrawn and
   which rule did it, turns spent after the task was already solved.
4. Compare the full harness with a lean one, then switch rules off one at a time. Each rule needs its own switch first.
5. Decide per rule: keep for all, keep only for the task size or model profile that needs it, or remove. A rule stays only
   if it raises the solve rate or saves time on something in the set.

**Done when** each rule has a measured reason, small tasks no longer trigger the app-build rules, and Bonsai app builds are
no worse than before. Likely first fix: ask for README, PRD and acceptance tests only for new builds, not for edits to
existing code.

## macOS on Apple Silicon (queued 2026-10-16; not started)

A Mac version of the app. Estimate: 3 to 5 weeks to a tester-quality alpha, with a Mac to work and test on and an
Apple Developer account ($99/year) for signing.

- **Already portable:** the Python backend, the React UI, the Qt window (PySide6), and the model runtime: PrismML
  ships macOS arm64 builds of its llama.cpp fork, and every Bonsai format is fully supported on Metal.
- **The agent's terminal** (the largest item, about a week): it is PowerShell today, in 68 lines across 15 files plus
  the tool descriptions and guides. A Mac needs a zsh/bash shell tool with its own prompts and guides, and new test
  runs of the 27B against it (the harness was tuned on PowerShell's behaviour).
- **Processes:** Windows process flags (38 lines in 23 files), `taskkill`, `.exe` names (93 lines in 18 files). One
  platform layer; 2 to 4 days.
- **Hardware:** unified memory. Size for the share of RAM the GPU may use (about 65 to 75%); the 27B needs a 16 GB
  Mac. hardware.py and runtimes.py get a Metal path; 1 to 2 days.
- **Windows-only features:** pywin32, Office automation in doc_create.py, desktop screen control, Startup-folder
  autostart, tray. Replace (login item, non-Office export) or switch off; 2 to 4 days.
- **Paths and browser:** `~/Library/Application Support`, Chrome or bundled Chromium instead of Edge; 1 day.
- **Packaging:** PyInstaller `.app` in a DMG, signed and notarized (without it Gatekeeper blocks the app); 3 to 5
  days. The installed-build updater question applies here too.

Cheaper first step whenever convenient, on Windows: put the shell, process and path code behind one platform layer
(2 to 3 days). It tidies the code and removes most of the risk from the port.
