# pssc-debug: why so many failed steps?

Review date 2026-11-21. Source: `/packets/psstools/pssc-debug/.work-packet/runs/62929736-*/journal.jsonl`,
`steps/*.failed-*/{meta.json,transcript.jsonl}`, `presence/`, and your terminal Claude transcripts in
`~/.claude/projects/-packets-psstools-pssc-debug/`. Follows `docs/pssc-debug-efficiency-review.md`.

## Numbers

The run has 420 committed steps and 27 failed attempts. They fall into two causes:

| Cause | Attempts | Steps | Wasted |
|---|---|---|---|
| `model wrote committed files: journal.jsonl` | 15 | 2, 96, 308, 318, 320, 325, 337, 339, 341, 343, 347, 349, 370, 389, 390 | about 3.0 h of step time, about $22 |
| `model exited with status 1` (account or login) | 12 | 110 (×6), 399 (×6) | 2 manual resumes each, about 1.5 h of waiting |

Since 2026-11-20 about one step in seven has failed with the first cause.

## Cause 1: wpk's own journal writes fail the step

The model did not write the journal. None of the 15 failed transcripts touch `journal.jsonl`. They
only write under `.pending/`, as they should.

The writer is wpk, from outside the step:

- `hookcmd._journal` appends `session-start` or `session-end` when **your** Claude session on the
  packet starts, `/clear`s or `/compact`s (`src/work_packet/hookcmd.py:234-240`). Its comment says
  this is meant to happen while a step runs.
- `attention.log_waits` (the board loop) appends `turn-waiting` when your session has sat idle for
  15 minutes (`IDLE_ESCALATE_S = 900`).
- The board's "mark seen" appends `seen`.

The executor snapshots `journal.jsonl` before the step and compares it byte-for-byte afterwards
(`executor._snapshot` / `_check`, `src/work_packet/executor.py:75-94, 752-758`). Any append fails the
attempt. `_restore` then rolls the journal back, so **those records are lost**, and the
dashboard's history loses its session and wait events. That is why this journal has only 7
`session-start` and 4 `turn-waiting` records.

The times line up. For each failed step, here is what your terminal session did while it ran:

| Step | Ran (UTC) | Your session during the step |
|---|---|---|
| 2 | 11-18 04:20–04:48 | 15-min idle mark (6cae) |
| 308 | 11-20 05:09–05:15 | 15-min idle mark (90b3) |
| 318 | 16:12–16:27 | `/compact` 16:24 |
| 320 | 16:33–16:44 | 15-min idle mark 16:41 |
| 325 | 17:38–17:56 | 15-min idle mark 17:39 |
| 337 | 18:58–19:03 | `/compact` 18:59 |
| 339 | 19:17–19:21 | 15-min idle mark 19:19 |
| 341 | 19:35–19:54 | 15-min idle marks |
| 343 | 19:59–20:13 | 15-min idle mark 20:11 |
| 347 | 20:35–20:47 | `/clear`, new session f9bc 20:38 |
| 349 | 21:04–21:20 | 15-min idle mark 21:19 |
| 370 | 23:54–00:09 | `/compact` 00:04 |
| 389 | 11-21 14:31–14:35 | `/clear`, new session 9580 14:32 |
| 390 | 14:49–14:57 | 15-min idle mark 14:56 (session 9580 waited from 14:41) |
| 96 | 11-18 16:47–16:52 | none found; probably the same kind of write (a `seen` or another session) |

14 of 15 match. The failures jumped on 2026-11-20 because you kept a long terminal session open on
the packet (strategy and unit-test discussion) while the runner worked. Each `/compact`, `/clear` and
15-minute pause cost a step.

A retry does not resume the work. It starts a new session and redoes the step. Step 389 ran for
4 min, failed, and then took 13 min and $1.49 on the retry.

## Cause 2: login and usage limits retried in 2 seconds

- **Step 110** (11-18): the account hit its usage limit (429). This is fixed. `executor._limited`
  now puts the packet to sleep until the reset, holds the profile, and does not count it as an attempt.
- **Step 399** (11-21 15:59): `Failed to authenticate: OAuth session expired and could not be
  refreshed`. Nothing classifies this today. The run exits with status 1, the next two attempts fail
  in 0.6 s each, and the packet is FAILED. Your "Retry. We're logged in again" at 16:10 still failed
  3 times in 2 s, so the session the runner uses was not logged in yet. "Try again" at 16:12 worked.

## What to change

1. **Treat journal appends from wpk as allowed** (fixes cause 1, about 1 step in 7).
   In `_check`, require only that the old journal is a **prefix** of the new one. Parse the added
   lines and accept them when their `type` is one that out-of-step writers produce (`session-start`,
   `session-end`, `turn-waiting`, `seen`, `request`, `handoff`, `note`, ...). In `_restore`, keep
   the accepted lines instead of truncating them. The pathhook already blocks the model's
   Edit and Write tools on `journal.jsonl`, so the byte-for-byte check only needs to catch a Bash
   `>>` from the model. A narrower option is to fail only on added `step-*` or `commit-*` records.
   Add a test in which a hook appends `session-start` in the middle of a step, the step commits, and
   the record survives.
2. **Classify auth failures like usage limits** (`model.py`). A result such as `Failed to
   authenticate`, `OAuth ... expired` or a 401 should not count as an attempt. Hold the profile, so
   the account's other packets wait too, and show "log in again" on the board as a blocking state
   rather than FAILED. Retry it when the board sees a later handoff, or every few minutes.
3. **Back off when a failure is instant.** Three attempts within 2 s and $0 are not three model
   failures. When an attempt ends in under about 5 s with no turns, wait (for example 1, 5, then 15 min)
   before the next one, or stop and ask. That covers the next kind of failure we have not seen yet.
4. **Nice to have: resume after a guard failure.** When the transcript is fine and only the guard
   tripped, resume the same session (`--resume`) so it rewrites `.pending/` instead of redoing the
   step. Item 1 removes most of the need for this.

Until 1 ships, you can avoid the problem by not using `/compact` or `/clear` in a terminal session on
a packet while the runner is working on it. Use a session in another directory to talk about it,
or pause the packet first.

## Status (2026-11-21)

Items 1 and 2 are implemented (not committed):

- **1, journal appends:** `executor._appended` / `_check` / `_restore`. A step passes when
  the journal only gained valid records of types the runner does not own (`RUNNER_RECORDS`:
  `step-*`, `commit-*`, `limit-wait`, `handoff`). A failed step's rollback keeps those records.
  Tests: `tests/test_executor.py` (`session-hook`, `write-journal` and `both-journal` fake faults).
- **2, expired logins:** `limits.looks_auth`, `StepResult.auth_failed`/`auth_hit` (Claude and
  Codex harnesses), and `executor._limited(kind="auth")`. The attempt is not counted. The profile
  is held with a backoff of 5, 10, 20, 40 then 60 min, and the board reason says "log in again,
  then wake the packet". A hand-off, wake or resume after the hold releases it
  (`_acted_since`). Other packets asleep on that hold become due at once (`_hold_lifted`).
  Tests: `tests/test_limits.py`.
- **Usage-limit holds (2026-11-23):** a wake, hand-off or resume now lifts a `limit` hold
  the same way, so `wpk note X --wake` works after the account's limit was lifted early.
  Before this, the wake made pssc-debug RUNNABLE, but the scheduler put it straight back
  to sleep until the stored reset two days later. If the limit is still in force, the next
  run hits it again and sets a new hold, for the cost of one run that is not counted.

Items 3 and 4 are not done.
