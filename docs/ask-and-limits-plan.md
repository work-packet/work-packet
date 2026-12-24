# Plan: keep packets working through usage limits and owner questions

Status: **Part L in progress; Part Q deferred** (2026-11-18). Background: `docs/pssc-debug-efficiency-review.md`. In pssc-debug, 6.5 of
7.2 idle hours were blocking `ask:`s (5.3 h) and an account usage limit that the runner treated as a failure (1.2 h).

Two parts, done in this order:

- Part L: usage limits. Small and self-contained.
- Part Q: questions. Q1 (default after a deadline) gives most of the gain. Q2 (ask and keep working) is
  larger and comes later.

## Decisions to confirm (recommendations first)

1. **Who sets the default deadline:** the owner, in config: `[ask] default_after = "2h"`, per board or
   project, overridable on one packet. The default is *off*. The model only marks single questions as never
   auto (`auto: false`). It never picks the deadline.
2. **Which questions may auto-apply:** only those with a `recommend` and no `weight: confirm`. Questions
   that carry `grants` or `request` are excluded, because they give permissions or send work to another
   project. Should requests be allowed when the target is the owner's own project? Recommendation: no, keep
   them manual.
3. **Syntax for asking without blocking (Q2):** `ask:` with `resume: now`, `in` or `at` keeps the packet
   working, and `ask:` with `resume: wait answer` blocks. Packets already in NEEDS_INPUT are unaffected.
   The alternative is a per-question `blocking: false`, which is more to read for one bit.
4. **Limit fallback when no reset time is known:** wait 15 min, then double each time up to 1 h, and never
   count it as an attempt.

## Part L: a usage limit is a timed wait

How it works now:

- `harness/claude.py:parse` keeps `is_error`, `subtype` and the result text, but drops `api_error_status`,
  `terminal_reason` and the status in `rate_limit_event`.
- `StepResult.failure()` (`model.py:61`) reports "model exited with status 1".
- `executor._fail` (`executor.py:428`) counts the attempt. The packet stays RUNNABLE, so the scheduler retries
  at once: 3 attempts in 2 s, then FAILED.

Steps:

- **L1. Parse.** Add `limited: bool` and `limited_until: datetime | None` to `StepResult`.
  - Claude: `api_error_status == 429`, a `rate_limit_event` whose status is rejected, or
    `/hit your .*limit/` in the result text. Take `limited_until` from the matching window's `resets_at`;
    if there is none, parse "resets 6:40pm (UTC)" (time of day plus zone, rolled to the next day if it
    has passed).
  - Codex: 429 or "rate limit" in the error message, without a time.
  - Check: unit tests on recorded result events (the step 110 transcript gives a real one).
- **L2. Executor.** In `_run`, check `res.limited` before `failure()`.
  - Move the attempt to `steps/NNNN.limited-<r>` and journal it as
    `{"type": "step-limited", step, run, until, why}`.
  - Set SLEEPING with `wake_at = until + 2 min` (or the fallback backoff from decision 4), and reason
    "usage limit; resumes HH:MM".
  - Leave `attempts` unchanged. Handle `.pending/` the way the `lost` path in `_recover` does.
  - The next step's prompt gets one line saying that the previous run was cut off by a usage limit and
    its partial work is in the tree.
  - Check: a fake-model behavior that returns the 429 result. The packet goes to SLEEPING with the right
    `wake_at`, `attempts` is 0, and after the wake the step runs and commits.
- **L3. Account-wide hold.** Record the limit on the account (keyed by harness profile, e.g. `claude@1`)
  in the history/runner state as `limited_until`.
  - `scheduler.due` and the dispatcher gate (`sched/gates.py`,
    `Reason("limit", ..., clears_at)`) do not start any packet on that profile before then.
  - This stops the other packets (fw-hdl-sync here) from each burning attempts against the same limit.
  - Check: two packets on one profile. One gets limited, and the other is not started until the time.
- **L4. Show it.**
  - The board card shows "usage limit, resumes 18:42" rather than FAILED.
  - `wpk stats` counts limited runs apart from failures. Their cost still counts in `wpk usage`.
  - `wpk resume` on a limited packet before the reset warns and asks for `--now`.
  - Check: tests in `tests/test_dash*.py` and the stats test.

## Part Q: questions that don't stall the packet (deferred)

Deferred by the owner, 2026-11-18. Questions are often how the owner and the agent align and re-align, so
the stop is wanted, not overhead. Kept here as a record; Q0 (setting `ntfy_url`) is the owner's call.

What exists:

- Questions already carry `recommend`, and `questions.fill(..., take_recommendations=True)` and
  `actions.answer` apply them, including `grants` and `sets`. The board has "Take the recommendations".
- ntfy pushes exist (`notify.py`), but **`[notify] ntfy_url` isn't set in `~/.work-packet/config.toml`**,
  and they only fire from the board loop. So you got no push for the 4 h question.

Steps:

- **Q0. Notification (setup, not code).** Set `[notify] ntfy_url`. Optionally lower `question_after_s`,
  which defaults to 5 min. The code change: the push says when a default will apply (after Q1).
- **Q1. A default after a deadline.**
  - Config `[ask] default_after` (decision 1) and a per-question `auto: false` in `questions.validate`
    and `normalise`.
  - At commit (`executor.py:933`), when an ask has at least one eligible question (decision 2), store
    `auto_answer_at` in meta next to NEEDS_INPUT.
  - When the deadline passes, the scheduler (`scheduler.due` and `executor._due`) or the board runner calls
    `actions.answer(pkt, {}, take_recommendations=True, by="deadline")`, so grants, `sets` and the
    journal behave as for a manual answer.
  - If some questions aren't eligible, only the eligible ones are filled and the packet stays
    NEEDS_INPUT, with no deadline left.
  - `prompt.handoff_section` marks those answers "(default: the owner did not answer by HH:MM)".
  - The protocol tells the model to keep the work after a defaulted answer easy to reverse, and that
    the owner may still answer later. A late answer arrives as a note (`actions.note`) with the answer.
  - Check: fake model asks with a recommendation, deadline 1 s. The packet resumes with the
    recommendation, and the hand-off says it was a default. A `weight: confirm` question still blocks.
    The answer form and card show "applies at HH:MM".
- **Q2. Ask and keep working.**
  - `ask:` with `resume: now`, `in` or `at` (decision 3) keeps the state from the resume. The questions go
    to meta `open_questions` with the step they were asked at.
  - `questions.of_packet` (gated on NEEDS_INPUT, `questions.py:151`), the "Needs you" column
    (`dash/data.py:795`) and `notify.items` also read `open_questions`.
  - Answering a packet that isn't stopped records an `answer` journal record and clears the question,
    without needing `admin`'s NEEDS_INPUT, PAUSED or FAILED check. The next step's prompt shows it as a
    hand-off does (from `journal.handoffs_since_commit`, which gets broader).
  - A later step that asks the same `id` replaces the open question. Q1's deadline applies to open
    questions too.
  - Protocol (`protocol.md:69-77`): keep working only on items that don't depend on the answer, and say
    in the body which items those are. Use `wait answer` when nothing can go on.
  - Check: fake model asks with `resume: now`. The next step runs at once, and the board lists the
    question while the packet runs. An answer given mid-step reaches the following step. `wait answer`
    still goes to NEEDS_INPUT.
- **Q3. Docs.** Update `docs/interaction.md` and `docs/question-ux-plan.md` where they say an ask
  stops the packet, plus the `wpk-*` skills that describe asking.

## Status

| Step | State | Note |
|---|---|---|
| decision 4 | accepted with L | decisions 1-3 belong to Q, deferred |
| L1 | done | `limits.py`; `StepResult.limited`, `limited_until`, `limit_hit()`; Claude: rejected `rate_limit_event` or 429 result; Codex: 429 / "rate limit" text |
| L2 | done | `executor._limited`: kept as `NNNN.failed-<run>` (not `.limited-`), so the existing "Last attempt" prompt and stats readers work; `step-failed` has `counted: false`, `limited: <wake>`; SLEEPING until reset + 2 min |
| L3 | done | per-profile hold in `$WPK_HOME/limits.json`, checked in `executor.step` before a run (not in the dispatcher); `limit-wait` journal record; "Run now" (`force`) ignores the hold |
| L4 | done, one gap | the reason shows on the packet page and task list; `wpk stats` counts limited runs separately from failures. Gap: the history store's `failed` column doesn't know about limits, so stats read from the store still count them as failures |
| tests | `tests/test_limits.py` (13) | fake model faults `limit`, `limit-text`, `limit-bare`, `limit-passed` |
| Q0 | deferred | |
| Q1 | deferred | |
| Q2 | deferred | |
| Q3 | deferred | |
