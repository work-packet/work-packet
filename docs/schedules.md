# Schedules

Status: **built and installed** 2026-12-25 (`schedules.py`). Answers `schedule-request.md`. The status table is at the end.

A schedule runs a command, or gives a packet a new task, every so often. It belongs to the project, not to a
memento: no step renews it, and a failed run does not end it.

    wpk schedule add collect --every "monday 05:41" --size c4-fast --output "data/*.json" -- python3 tools/collect.py
    wpk schedule add report --every month --step "Write the monthly report; see REPORTS.md" --notify push
    wpk schedule list | show | run | pause | resume | rm

## What the review of the request found

| Request | Finding | Here |
|---|---|---|
| One packet for all runs, or a child per run? | Decided 2026-10-31 (`triggers.md` §11): a step run is a hand-off to the root packet | Kept. Command runs need no packet task: they are long-job records |
| 4: pausing the project does not disturb the schedule | `triggers.md` §3.1: pausing holds firings | Both: commands run anyway; a step run is *held*, and starts once the packet is free. The schedule stays armed |
| Busy when due | `triggers.md` had skip or queue | One rule: a run held or running absorbs later due times, and counts them |
| 7: host | Sizes already carry a host constraint (`c4-fast` is a9550 only) | `--size`, for commands. Steps use the project's size |
| `collect.py` exited 0 with no `gh` login | wpk can't see that | `--size`; the script now exits non-zero |
| Told of new output | Not in the request; asked for 2026-12-25 | "Telling you", below |

`roadmap-v2.md` D3 wants triggers, reminders and watchers in one agenda. This is its "runner, by time" part. The
definitions are one table per entry, so they can move there.

## When it runs

`--every` takes, in the project's `tz`:

| | |
|---|---|
| `monday 05:41`, `mon,thu 05:41` | those days |
| `daily 07:00`, `weekday 08:30` | each day; Monday to Friday |
| `month`, `month 15 09:00` | the 1st, or that day (the last day, in a shorter month) |
| `4h`, `30m`, `2 days` | that long after the last due time; 5 minutes at least |

With no time of day it is 09:00. A time a clock change skips moves forward by the gap; one that comes twice is the first.

- **Missed runs catch up once.** wpkd was down for three Mondays: one run, which says how late it is and that two more were missed.
- **A run never overlaps the last one.** What falls due meanwhile is counted on the run, not queued.
- **Paused, or the project is done:** nothing runs, and nothing is caught up afterwards. Marking the project done says which schedules stop.
- `wpk schedule run` runs it now. It also starts a step run on a packet that is paused, which the timer never does.

## Two kinds of run

- **A command** is a long job (`long-jobs.md`): the pool's backend starts it, at the size asked for, with a time limit (`--time`, 1 hour).
  No model, no tokens. It leaves the packet alone: no step is told about it, and it does not stop the packet finishing.
- **A step** hands the root packet a new task, as Compose does. It waits while the packet is busy, paused, asks you something, or
  failed at something else, and while you are working in the project. The run ends when the task does.

## Telling you

The rule: **you hear about output, not about runs.** "It ran" is on the schedule's page and is never a notification.

What counts as new output:

| Output | How |
|---|---|
| A file that is new or changed | `--output GLOB`, compared from before the run to after it |
| Something the command says | `wpk job signal "12 repos lost traffic"` in the script |
| A step's report | always, unless `--output` is given: then only if a file changed |

A command with neither runs silently. A run that changes nothing is silent too.

How loudly, `--notify`:

| | New output | A failure |
|---|---|---|
| `quiet` | on the schedule's page only | on the board |
| `board` (default) | under Review on the Desk; in the digest, if you have one | under Act on the Desk; in the digest |
| `push` | also pushed at once (ntfy, and browser notifications) | also pushed at once |

- **One item per schedule, not per run:** "3 runs with new output", with the newest one's headline and files.
- **Opening the schedule's page is seeing it.** The item goes, and comes back with the next new output.
- **A run of failures is one item**, notified once, from the first. The next run that works clears it.
- Pushes keep the rules in `notify.py`: snoozes, meetings, `max_per_hour`.

## Files

    <project>/schedules.toml                  the definitions; edited while steps run
    <project>/schedules/<name>/state.json     next due time, the run in progress, what you have seen
    <project>/schedules/<name>/runs.jsonl     each ended run: due, start, end, exit, host, files, the end of its output

`runs.jsonl` is kept when the schedule is removed. wpkd does the work on each dispatcher pass (`schedules.sync`) and wakes for the
next due time. `wpk tick` does the same pass, so a site with only cron works.

## Not built

- Other sources (push, CI, a series), and adding or editing a schedule on the board (it can run, pause and resume one).
- Spaces, series and items (`routines-and-outputs.md`). "New output" is where they would plug in.
- A check on what a run produced ("at least 100 repos"). For now, exit non-zero.

## Status

| Step | | State |
|---|---|---|
| 1 | Recurrence in `clock.py` | done |
| 2 | `schedules.py`: definitions, runs, catch-up, overlap | done |
| 3 | `wpk schedule`, `wpk ps`, done | done |
| 4 | The board: Scheduled, the schedule's page, items | done |
| 5 | Push and digest | done |
| 6 | Install; move `project-pr` off `WEEKLY.md` | done 2026-12-25 (`e7b0acf`) |

Tests: `tests/test_schedules.py`. Also run by hand on 2026-12-25: a real `wpk serve` on an empty home, one schedule with output and one that fails.

Step 6, as done: the shared install was replaced (the old package is `/packets/opt/wpk-pkg-backup-383fad1`) and wpkd restarted in place.
`project-pr` has the schedule `collect` (Mondays 05:41, `c4-fast`); a trial of the same command through wpkd got 169 repos on a9550.
Its `resume: at` loop is ended by pausing the packet, and `WEEKLY.md` is now a pointer. a9550's local zone is UTC, so 05:41 is the time it was.
The first scheduled run is 2026-12-28.
