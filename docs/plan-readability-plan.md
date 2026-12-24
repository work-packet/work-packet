# Plan: make the plan outline readable

Status: **steps 1 and 3 done (uncommitted); 2 and 4 not started** (2026-11-19).

## The problem

`state/outline.md` has two readers. The agent wants commands, files and checks. The owner wants to know
what each item delivers and whether it's done. Today every line tries to serve both, and the agent's needs
win. A finished pssc-debug item:

> `[x] P3.6c2 (2026-11-19) `pssc test [--watch] --platform sim:<s>` (testing/sim_platform.py) — test_devenv_sim_channel.py `test_sim_platform*` (14); unit 3759.`

The line has seven pieces: an ID, a date, a command, a source file, a test file and test name, a test
count, and a suite total. In plain words it means "tests can run against a live simulator and rerun when
the source changes."

- The protocol already says "Keep results out of the outline" (`protocol.md`, Working through a plan), but
  nothing checks it. The dates and test counts are results.
- Lines grow when they're ticked, so finished items are the noisiest.
- pssc-debug's outline is 7.7 KB, close to the 8 KB at which it stops being shown first in the prompt.
- The plan page already knows which steps worked on an item and when, but only shows step summaries (the
  readable part) as hover text.
- Phase headings say nothing about what the phase delivers.

## Steps

1. **Protocol: title first, detail under it.** Each item starts with a plain-language title (what someone
   can do once it's done, about 12 words, no code). Commands, files and the check go in indented `- `
   bullets under it, which the parser already reads as `details`. No dates, step numbers or test counts,
   because the dashboard records them. One sentence under each heading on what the phase delivers.
2. **A nudge at commit (later).** When a step ticks an item and its first line grows with dates or
   counts, or goes over about 120 characters, the next prompt gets one line asking it to move results to
   `state/log.md`. A warning, never a rejection.
3. **The plan page shows the readable part.**
   - The parser splits each item's text into `lead` (up to the first ` — `), `tail` (the rest) and
     `date` (a leading `(YYYY-MM-DD…)`). Old outlines get some benefit too.
   - The page shows the lead, plus the first line of the last step's summary under finished items.
     "Show detail" adds the tail, the detail bullets and the date.
   - The live view's outline list shows the lead, with the full line on hover.
4. **Plain titles for old outlines from a cheap model (optional).** For items without a plain title, a
   Haiku call (like `scribe.py`) writes one, cached against the item's text. Only for catching up; step 1
   fixes the cause.

## Status

| Step | State | Note |
|---|---|---|
| 1 | done | `protocol.md`: summary's first line in plain words; outline items as id + plain title with `- ` detail bullets, a sentence per phase heading, no dates, steps or counts; the "shrink" rule keeps the title, not a result |
| 2 | not started | |
| 3 | done | `plan.split` (`date`, `lead`, `tail` on each item); plan page shows titles plus the last step's summary under done items, "show detail" (`?detail=1`) adds tail, bullets and date; live view shows `data._plan_title`. Tests in `tests/test_plan.py` |
| 4 | not started | optional. On pssc-debug, step 3 drops dates and counts, but titles and summaries are still code: only a rewrite fixes old items |
