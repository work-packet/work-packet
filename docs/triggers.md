# Triggers: projects that run on events

> Superseded in part (2026-11-06) by `collaboration.md`: §3.1 (held on
> PAUSED/NEEDS_INPUT) is generalised to presence and autonomy (§4.4, §5.3).

Status: Draft 1, 2026-10-31. The *time* source is built, as **schedules**
(2026-12-25, `schedules.md`, which says where it differs). The other sources
and the Events tab are not.

## 1. The question

Today a project does work only when a person hands it a prompt: they write
an instruction on Compose (or run `wpk next`), and that becomes a new task
on the root packet. The next step is projects that do work **on their own,
when an event happens**. Time comes first ("every Monday at 07:00"). Other
sources (a push, an issue, a series crossing a threshold) come later.

The proposal:

- A project can have **triggers**.
- Each trigger has **one event source** and **its own prompt**.
- A project can have several triggers, from different sources.
- Triggers are edited on a project **Events** tab that works like Settings.

## 2. How this relates to "routines"

docs/routines-and-outputs.md §6 already sketched a single `[routine]`
table: one `every`, one `brief`, and a fresh child per firing. Triggers
generalise that design rather than replace it:

| routines-and-outputs.md | this doc |
|---|---|
| one `[routine]` table per project | any number of triggers per project |
| `every` / `brief` | `source = "time"` + schedule, with a prompt per trigger |
| `on = "push:…"` reserved (§6.4) | `source = "push"` etc., the same shape |
| probe, publishes, overlap | kept as per-trigger keys, built later |
| budget per run | the project's limits (Settings) apply |

"Routine" can stay as the word for a project whose work comes mostly from
triggers. It isn't a separate kind of object.

## 3. What a firing does

**Decided (2026-10-31): a firing is a hand-off to the root packet, exactly
as if a person had typed the trigger's prompt on Compose.**

- It uses the same path as Compose and `wpk next`:
  `actions.continue_(pkt, instruction, by="trigger:<name>")`, then
  `runner.poke()`.
- The new task appears on the Tasks tab like any other, with its source
  marked. The project's Tasks tab becomes its run history, and its Cost tab
  shows what the triggers cost. This matches routines-and-outputs.md §6.1.
- The packet keeps its memory (`state/`, memento) from run to run, so
  "compare with last time" works even before spaces (§6.2) exist.

The alternative is a **fresh child packet per firing**, which is what
routines-and-outputs.md chose. It allows runs to overlap and keeps each run
small, but a run then starts with no memory and needs spaces in order to be
useful. I suggest starting with the hand-off and adding `mode = "child"` per
trigger once spaces exist. This was confirmed on 2026-10-31.

### 3.1 When the project is busy

`continue_` only accepts a root that is COMPLETED, NEEDS_INPUT, PAUSED or
FAILED. If a firing comes due while the project is running (or is RUNNABLE
or SLEEPING), the trigger's `overlap` key decides what happens:

- `skip` (default): record a *skipped* firing and wait for the next due
  time.
- `queue`: keep **one** pending firing and deliver it as soon as the root
  can take it. Several missed firings still collapse into one.

**NEEDS_INPUT and PAUSED** are held. `continue_` would accept both, but
a firing on top of an unanswered question would bury that question, and a
person who paused a project expects it to stay quiet. A firing that comes
due in either state is treated as if the project were busy (`skip` or
`queue`, as above). Answering the question or resuming the project lets a
queued firing through. There is no override key.

### 3.2 Missed firings (server down)

The rule is to **catch up once** (roadmap.md design rule 3, as with
systemd's `Persistent=true`). When wpkd starts and a trigger is overdue, it
fires one time, not once for each missed period.

### 3.3 What the prompt contains

The instruction handed off is the trigger's prompt plus a short preamble:

```
[trigger daily-ci · time · due 2026-11-02 07:00 PST · fired 07:00:41 (on time)]
<contents of the trigger's prompt>
```

The time and the due time are from roadmap.md design rule 4. Later sources
add their own lines (the push SHA, the issue URL). Prompts can use a few
fixed placeholders (`{due}`, `{last_fired}`, `{last_outcome}`). There is
no templating language.

## 4. Storage

Triggers must be editable **while the project is running**, so that a
person can pause a noisy trigger without waiting for the run to finish.
`project.toml` is a poor home for them: `change_settings` takes the root
lease and refuses while a step runs. Instead:

```
<project>/
  triggers.toml          definitions (user-edited, via Events tab or CLI)
  triggers/<name>.md     each trigger's prompt
  state/triggers.json    runtime: last due, last fired, last outcome, pending
```

`triggers.toml`:

```toml
[[trigger]]
name = "daily-ci"
source = "time"
every = "daily 07:00"       # or "4h", "mon 07:00", "1st of month 09:00"
# cron = "0 7 * * 1-5"      # alternative to every, for people who want it
tz = "America/Los_Angeles"  # defaults to the project's tz
prompt = "triggers/daily-ci.md"
enabled = true
overlap = "skip"            # skip | queue
# later: probe, mode = "child", publishes
# model and limits come from the project's Settings, not the trigger
```

- The `every` grammar extends the `resume:` parser in `clock.py`. `every`
  is already reserved there as "Stage 2".
- Runtime state is kept apart from the definitions, so editing a trigger
  doesn't touch its history. Projects aren't always git repos, so nothing
  here relies on git.
- Every edit adds a journal record, `{"type":"triggers", "by", "changes"}`,
  so history shows who changed what. **To check in step T1:** whether a
  journal append needs the lease while a step is running. If it does, keep
  edits in `state/triggers.log.jsonl` instead.

Validation lives in `schema.py` as `validate_triggers`, modelled on the
`[[watch]]` validator. That validator already checks an `every` duration
and its minimum of 1m. Triggers should use a minimum of 5m, and
`WPK_NOW` lifts the minimum in tests.

## 5. Where the clock runs

Triggers run in **wpkd**, in the `wpk-watch` loop (`dash/runner.py`,
`_watch_loop`, 60 s tick). Watchers and `pr.sync` already run there.
routines-and-outputs.md R3 put routines in the same place.

Each tick:

1. For each registered project with `triggers.toml`, it works out which
   triggers are due, using `clock.now()` so that `WPK_NOW` works.
2. It fires each due trigger as described in §3, or records it as
   skipped/queued.
3. It delivers queued firings to roots that can now take them.
4. If anything fired, it pokes the dispatcher.

- With no daemon running, nothing fires. `wpk tick` should also evaluate
  triggers, so that a cron-only site (`wpk serve --ensure` or `wpk tick`
  from cron) still works.
- A 60 s tick is accurate enough for minute-level schedules. If that
  becomes a problem, the loop can sleep until the next due time instead.

## 6. Recording: the dash must show past firings

The dashboard is central, so it must be possible to answer "what did this
trigger do last week" after the fact.

- **On the hand-off:** the `handoff` journal record gets
  `trigger = {"name", "source", "due", "fired"}` in addition to
  `by = "trigger:<name>"`.
- **On tasks:** `data.tasks` rows and the history `task` table gain a
  `source` column (`null` means a person). The Tasks tab shows a small
  "⏱ daily-ci" mark on tasks a trigger started.
- **Firing log:** `state/triggers.jsonl` gets one line per evaluation that
  did something: `fired`, `skipped (busy)`, `queued`, `delivered`, or
  `error`. It records the due time and the task number. The Events tab
  reads this file, and the archiver copies it into history so past results
  survive after the project is archived.

## 7. The Events tab

The new tab is `/p/{project}/events`. It sits between Cost and Settings in
`_tabs.html`, and its layout follows `project_settings.html`.

```
Overview  Tasks  Steps  Cost  Events  Settings  Console

Triggers                                             [+ Add trigger]
┌──────────────────────────────────────────────────────────────────┐
│ ● daily-ci     time  daily 07:00 PT      next  Mon 11-02 07:00    │
│                overlap skip              last  Sun 07:00 → task 14 ✓│
│                [Edit] [Edit prompt] [Run now] [Disable] [Delete]  │
├──────────────────────────────────────────────────────────────────┤
│ ○ weekly-sum   time  mon 08:00 PT        disabled                 │
└──────────────────────────────────────────────────────────────────┘

Recent firings
  Sun 11-01 07:00  daily-ci   fired       task 14  completed  $0.42
  Sat 10-31 07:00  daily-ci   skipped     project was running
  Fri 10-30 07:00  daily-ci   fired       task 13  completed  $0.37
```

- **Edit** opens an inline form with name, source (only *time* for now),
  schedule (`every` text with a live "next 3 runs" preview, or `cron`), tz,
  overlap and enabled. Edits are saved with POST and an `action=` field,
  in the same style as `configure`.
- **Edit prompt** edits `triggers/<name>.md` in a textarea, like Compose.
- **Run now** fires the trigger immediately, through the same overlap
  rules. It is marked `manual` in the log.
- **Disable** and **Delete** take effect at once, even while the project is
  running.
- The Overview gets a one-line "Next: daily-ci Mon 07:00" line. Later, a
  board-level "Upcoming" list can replace Watchers (routines-and-outputs.md
  §9).

## 8. CLI

```
wpk trigger list   [project]
wpk trigger add    <project> <name> --every "daily 07:00" --prompt FILE
wpk trigger edit   <project> <name> [--every …] [--enable|--disable] …
wpk trigger rm     <project> <name>
wpk trigger fire   <project> <name>        # "Run now"
wpk trigger next   <project>                # next due times, for checking a schedule
```

## 9. Later sources

Each source is a small class that answers one question: "is this trigger
due, and what context goes into the preamble?"

- **time** — this design.
- **watch** — the existing `[[watch]]` pollers (issues, PRs). A watcher
  that today *creates a project* could instead *fire a trigger* on an
  existing one.
- **probe** — a script decides (exit codes 0/10, routines-and-outputs.md
  §6.3). This is "time + probe" rather than a separate source.
- **push / series / page** — as listed in routines-and-outputs.md §6.4.

## 10. Plan

| step | content | status |
|---|---|---|
| T1 | `triggers.toml` schema and validation; `every` grammar in `clock.py`; next-due calculation with `WPK_NOW` tests | not started |
| T2 | evaluation in `_watch_loop` and `wpk tick`: fire via `continue_`, skip/queue, catch-up once, firing log | not started |
| T3 | `trigger` on the handoff record; `source` in `data.tasks` and the history `task` table; mark on the Tasks tab | not started |
| T4 | Events tab: list, add/edit, prompt editor, run now, enable/disable/delete, recent firings | not started |
| T5 | `wpk trigger` CLI | not started |
| T6 | real-model check: a project with a 5-minute trigger, run under wpkd for 3 firings (one while busy) | not started |

## 11. Open questions

1. ~~Firing as a hand-off to the root, or as a child per firing (§3)?~~
   **Decided 2026-10-31:** a hand-off to the root; `mode = "child"` later.
2. ~~Per-trigger model or budget?~~ **Decided 2026-10-31:** no. Firings
   use the project's configured model and limits (Settings). There are no
   per-trigger keys.
3. ~~NEEDS_INPUT: hold or fire?~~ **Decided 2026-10-31:** hold (§3.1).
4. ~~Do a paused project's triggers fire?~~ **Decided 2026-10-31:** no;
   pausing holds them (§3.1).
