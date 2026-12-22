# pssc-debug: is step-splitting costing time or tokens?

Review date 2026-11-18. Source: `/packets/psstools/pssc-debug/.work-packet/runs/62929736-*/journal.jsonl`
and the step transcripts (124 committed steps, 8 failed attempts).

## Numbers

| | |
|---|---|
| Wall clock (step 1 to step 124) | 17.9 h (04:20 to 22:11 UTC) |
| Busy (sum of step durations) | 10.7 h, so the duty cycle is about 60% |
| Cost | $141, $1.12 median per step |
| Step size | 4.6 min median, about 65 turns, 36 tool calls |
| Context per step | about 22k tokens at the first turn, 68k at the last (95k max) |
| Runner overhead between steps | a few minutes in total |

## Where the idle 7.2 h went

| Gap | Cause | Lost |
|---|---|---|
| 09:34 to 13:47 | step 56 `ask:` at the Phase 1 gate (the hand-off note asked for that gate) | 4.2 h |
| 20:42 to 21:45 | step 120 `ask:` for approval to send request `vscode-p212` | 1.0 h |
| 17:50 to 19:00 | step 110: the account hit its session limit (429, "resets 6:40pm UTC"). The runner used up its 3 attempts in 2 s and set FAILED. A resume at 18:32 was still before the reset and failed 3 more times. The final resume came at 19:00. | 1.2 h (about 20 min after the reset) |
| other | step 2 and step 96 failures, 2 min ask at step 60 | about 0.6 h |

About 5.3 h was blocking asks and 1.2 h was the rate limit. The runner's own overhead was small.

## Tokens: step-splitting vs one terminal session

Splitting into steps likely **saves** tokens. Each step starts at about 22k tokens of context and
ends around 68k. One long terminal session doing the same 8,000+ turns would carry far more
context on every call until auto-compact fired. Cache reads make up most of the token volume
(194M of 204M), so smaller context per call matters most. That is an estimate: I did not measure
a terminal run of the same work.

The fixed cost per step is real but modest: the step prompt and system text (about 28 KB) plus
re-reading the code being worked on. 41% of context tokens are processed before a step's first edit.
Some of that is investigation the work needs anyway, not overhead.

## Time inside steps: the test suite

The full `tests/unit` suite takes about 77 s, and 114 of 124 steps ran it.

- 146 full runs took 3.2 h, which is 30% of busy time.
- 41 of those runs (about 1 h) came **before the step's first edit**. They re-verified a tree the
  previous step had already left green, because mementos say "First action: full unit run".

## Efficiencies to build in

1. **Rate limits are a wait, not a failure.** When the model result is a 429 or "session limit · resets
   <time>", set `wake_at` to the reset time (plus a little margin). Don't count it against
   `max_attempts`, and don't go to FAILED. Nothing in `executor.py` handles this today. `sched/budget.py`
   already reads quota `resets_at`, so the scheduler could also slow concurrent packets as the limit gets
   close. fw-hdl-sync was using the same quota at the same time.
2. **Asks that don't stall the packet.** This is the largest item (5.3 h). Options, roughly in order of value:
   - *Ask with a default and a deadline:* "proceeding with my recommendation at <time> unless you
     answer". The step 56 ask had a clear recommendation, and the packet then did what it recommended.
   - *Ask and continue:* allow `ask:` together with `resume: now`, so the packet keeps working on items
     that don't depend on the answer. Today the protocol says "no step runs until they hand it back".
   - Notify the owner (push, mobile) when a packet goes to NEEDS_INPUT, if the board doesn't already.
   - Hand-off notes that say "stop and ask at the phase gate" create planned stalls. Consider
     "report at the gate and continue unless the report finds problems".
3. **Don't re-verify at step start.** At step end, record "suite green" along with a fingerprint of the
   tree: a git tree hash when there is one, otherwise a hash of file mtimes and sizes, since packets
   aren't always git. The next step skips the full run when the fingerprint matches. Saves about 1 h here.
4. **Steer the test strategy in the protocol:** run targeted tests while editing and the full suite once
   at step end. Use `pytest -n` when xdist is present. The 105 runs after an edit (2.2 h) are partly
   needed, but several steps ran it 3 to 6 times.
5. **Optional: bigger steps.** Context ends at about 68k, so there is room for 2 items per step. That halves
   the per-step startup cost. It is a smaller gain than items 1 to 4.
