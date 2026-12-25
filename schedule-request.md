# Request: scheduled tasks (run this every so often)

Status: built 2026-12-25, not installed (`docs/schedules.md`). Written 2026-12-25 from the `project-pr` packet, against `main` at `383fad1`.

**Files, probably:** `src/work_packet/clock.py`, `schema.py`, `executor.py`, `views.py`, `cli.py`, `dash/`, `docs/roadmap.md`

## Problem

I want a task that is *scheduled* every so often, for example a script each Monday at 05:41.
wpk has no such thing. The nearest is a packet that ends each step with `resume: at <time>`,
and that is the wrong shape:

- It shows as `SLEEPING`: a piece of work that dozed off, not a job with a schedule.
- The cycle lives in the memento. The agent works out the next date itself, and one failed or
  forgetful step ends it. `docs/roadmap.md` ("Scheduled resumption", rule 2) already warns of this.
- Every run costs a model step, even when the work is one fixed command.

`every:` is on the roadmap for Stage 2; `clock.py` rejects it today ("Stage 2 adds it").

## Use case

`/packets/main/project-pr/tools/collect.py` takes a 40-second snapshot of GitHub and PyPI numbers.
It needs no model. GitHub keeps 14 days of traffic, so two missed weekly runs in a row lose data.
A natural second schedule is a monthly step, with a model, that writes a report from the snapshots.

## Wanted

1. **A schedule is its own thing, set by the owner.** It belongs to a project and has a name, a
   recurrence and what to run. It is not in the memento, and no step has to renew it.
   Something like (names are only a suggestion):

   ```
   wpk schedule add collect --every "monday 05:41" -- python3 tools/collect.py
   wpk schedule add report  --every "month" --step "Write the monthly report; see WEEKLY.md"
   wpk schedule list | run <name> | pause <name> | resume <name> | rm <name>
   ```

2. **Two kinds of run:** a plain command (no model, no tokens), or a packet step with an instruction.
3. **It reads as scheduled.** The board and `wpk ps` say `Scheduled`, with the recurrence, next run,
   last run and its result. Not `SLEEPING`.
4. **The packet stays usable.** Working in it by hand, pausing it or finishing other work does not
   disturb the schedule. Marking the project done stops it, and says so.
5. **Failures are visible and don't end it.** A failed run needs me on the board; the next one still runs.
6. **Missed runs catch up once,** as in roadmap rule 3. A run never overlaps the previous one.
7. **The run can be tied to a host.** Steps go to a9550 or p5810, and only a9550 has a `gh` login.
   On p5810 `collect.py` gets 0 repos and 6 errors, and still exits 0. A size or host on the schedule would do.
8. **Each run is recorded:** start, end, exit status, host, and the end of its output.

## Open questions

- One packet for all runs, or a fresh child per run? (Also open in `docs/roadmap.md`.) For plain
  commands, neither may be needed: `wpk job` records could hold them.
- Time zone: the project's `tz` seems right.

## Done when

- The `collect` example above runs on two scheduled dates with no model step, using `WPK_NOW` in tests.
- Tests cover a failed run, a missed run, an overlap, a paused schedule and a DST change.
- `project-pr` can drop `WEEKLY.md` and its `resume: at` loop.
