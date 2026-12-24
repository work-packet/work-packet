# Focus brief by an agent: plan and status

Design: `docs/focus-brief-review.md`, under "Revision: an agent writes the brief". Summary: an
algorithm gathers a bundle, one model call writes the brief as JSON, and the algorithm checks and
renders it. The old scored brief stays as the fallback.

## Steps

| # | Step | Status |
|---|------|--------|
| 1 | `briefagent.gather`: open packets (ball, open questions in full, status, report outcome, journal events in the window), unreadable registry entries, Claude sessions in the window (compressed: prompts, last reply, active minutes; gated), git state of the packet and session repos, past briefs and feedback → `briefs/<day>.bundle.json` | done |
| 2 | `briefagent.write`: prompt + `claude -p` (no tools, `[focus] model`, default sonnet, `budget_usd`) → JSON; `validate` drops unknown projects and clips | done |
| 3 | `brief.build` calls it; the agent's sections go in `b["agent"]`, and `b["focus"]` is mapped from them (so the overview, `focus_line` and the repeat check still work); `render` prints the agent's sections; fallback to the scored brief | done |
| 4 | `[focus]` keys: `agent`, `model`, `budget_usd`, `sessions`; schema validation | done |
| 5 | Fixes in the fallback: never truncate a question (`_overnight`), and stop counting IDE and studio sessions as "your turn" in Needs you | done |
| 6 | Tests: gather on a fake home, validate, build with a stubbed model, fallback on a bad reply; conftest stubs the model so no test calls `claude` | done |
| 7 | Real run against the live home | done (11-08, three runs: sonnet, $0.39–0.49, about 3 min each) |
| 8 | Dash: the brief page draws Decide (one form per packet with all its open questions: Answer and hand off, Take the recommendations) and Close out (a done button) itself, from `brief.live_rows`; the overview shows "N to decide · M to close out" | done |
| 9 | Questions left open in a session: the scribe's draft gains `asked`; `scribe.record_ask` keeps the latest per session in `<run>/session-asks.json` (a week; cleared by a later draft without one; hidden after a checkpoint by hand); the bundle carries them as `session_questions` and the brief shows them under Decide, marked "asked in a session" | done |
| 10 | Proposed runs (asked for on 11-08): the model proposes `runs` (packet, title, a self-contained instruction, why, `outward`) for COMPLETED, PAUSED or FAILED packets. The brief page lists them unticked, with each instruction editable. Go (`POST /brief/run`) calls `brief.launch`, which hands each ticked packet to the runner through `actions.continue_`, with a note naming the brief. The run records `launched` (when, who, the instruction sent, edited or not, outcome) in the day's brief, so the history stays on the Desk | done |
| 11 | While the model writes (11-09): `brief.writing()` gives when it started. The page shows a progress bar (elapsed time against about 3 minutes, ticking every second) above the scored brief, polls every 10 s, and reloads when the model's brief is in. The board loop's morning build (`maybe_build`) now goes through `build_soon` too, so the loop no longer waits about 3 minutes on the model | done |

## Status

2026-11-09: the "module has no attribute open_asks" error was the dash server still running code
from before the change (`scribe` was loaded at startup, `briefagent` came fresh from disk). It was
fixed by the restart. After a restart, Rebuild showed only the scored brief for the ~4 minutes
the model took, with no sign that anything was coming; step 11 fixes that.

2026-11-08: all steps done, not committed. `tests/test_brief.py` has 14 tests and `test_scribe` has 1 new test; all pass. Full suite on the final code: 1471 passed, 15 skipped (11-09, with step 11: 1472 passed, 15 skipped).
Files: `src/work_packet/briefagent.py` (new), `src/work_packet/prompts/brief.md` (new),
`brief.py` (build/_scored/_take/apply_feedback/build_soon/render), `scribe.ask_model(model=)`,
`schema._validate_focus`, `cli brief --no-agent`, dash `/brief/build` (scored now, the model's in a
thread) and `/brief/feedback` (filters, no new model call), `brief.html`, `overview.html`,
`tests/conftest.py` (`_no_brief_model` stubs the model in every test).

The first real brief is `~/.work-packet/briefs/2026-11-08.md`, and its bundle is
`2026-11-08.bundle.json` beside it.

Config (`[focus]` in config.toml):
- `agent = true` (default)
- `model = "sonnet"`
- `budget_usd = 0.5`
- `sessions`: unset follows the scribe switch.

Known gaps:
- It takes about 3 minutes, so the dash builds it in a thread and shows the scored brief until
  the model's is ready.
- Session digests are made by an algorithm (prompts, last reply, active minutes). A
  per-session model summary was not needed on this first run.
- The model can still get facts wrong from thin digests. Example: the picorv32 "DMA" vs "AES"
  target on the first run.

The dash server you have running still has the old code. Restart it (`wpk serve --restart`) to
see the new brief page.

Ideas not built:
- `wpk brief --run N`, the same as Go, from the CLI.
- A per-packet autonomy check before Go. Today the runner's own autonomy settings decide what
  a handed-off step may do. The ⇡ mark only warns that a run pushes or sends.
- Asking the model about one row ("why this?", "rewrite the instruction") from the page.
