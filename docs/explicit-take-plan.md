# Explicit take: looking at a packet doesn't take it from the runner

Status: **plan, not started.** Amends `docs/collaboration.md` §5.1 (decision D15) and principle P3.

Terms: a **packet** is the whole wpk project (the code calls it `project`). A **batch** is a runner session (the code calls it a `step`).

## Problem

Opening an interactive session on a packet that's in flight stops the runner, even when you only open it to browse or research. Three mechanisms cause this:

1. **Opening claims.** The board's Open (`dash/app.py:2491`), `wpk ide` without `--look` (`cli.py:2590`) and dispatch `--open` (`cli.py:414`) call `actions.claim`. That pauses the whole packet with reason `claimed` until you hand it back.
2. **Presence holds.** Any Claude Code session in the packet sends hook beats (`hookcmd.py`). While a beat is fresh (`presence_ttl`, 600 s), the scheduler's `presence` gate (`sched/gates.py:167`, via `presence.holds`) won't start a batch.
3. **Hand edits hold.** `presence.edits_hold` keeps the runner waiting for 10 minutes after files in the packet are edited by hand.

## Rule (replaces D15)

> The runner stops only when you **take** the packet. Opening, reading and researching never take it. A take covers the whole packet: every node the runner would run is paused, and a running batch finishes first. It lasts until you hand the packet back (a hand-off, Resume, or `wpk release`).

Presence becomes information: the card shows who is in the packet, but the scheduler doesn't gate on it.

Safety net, on by default and configurable: if a person **edits** files in the packet while the runner has it, the runner doesn't start the next batch, and the card offers **Take it?**. A session that only reads never triggers this.

## Steps

- [ ] **T1. Opening doesn't claim.** Remove `actions.claim` from `ide_open`, `cmd_ide` (`--look` becomes the default; add `--take`) and `_open_for_you`. Dispatch `--open` still needs the kickoff to wait for the first session: check whether that path needs a take or only the kickoff file.
- [ ] **T2. One take verb at packet scope.** `wpk take <packet>` / `wpk release <packet>` call `actions.claim` / `resume_project`. The studio's per-node `executor.take` keeps working when given a WPID, or moves under another name: decide during T2. Check the reason string: keep `claimed`, or rename it to `taken` and accept both when reading.
- [ ] **T3. Board.** Add a **Take** button and an **Open and take** choice next to Open. The card of a taken packet shows "taken by <you>" and a **Hand back** button.
- [ ] **T4. In-session skill.** Add a `/wpk-take` skill (`skills.py`) next to `/wpk-handoff`. The console keeps `/take`.
- [ ] **T5. Presence no longer gates.** Remove `presence` from `GATES`, or reduce it to the edits check. Keep presence records for display and the timelog.
- [ ] **T6. Edit safety net.** Keep `edits_hold` behind `[ide] hold_on_edit = true`. It gates only the start of a new batch, and the card says why ("you edited files 3 min ago: take it, or hand it off").
- [ ] **T7. Migration.** Packets already paused with `claimed` stay paused. The board shows "paused because you opened it earlier: give it back?" with one click to resume.
- [ ] **T8. Docs and tests.** Update `collaboration.md` §5.1 / P3 / Q1 (record this as decision D-next), `collaboration-guide.md`, and the tests in `test_dash`, `test_console`, `test_desktop`, sched gates, and the `wpk ide` CLI.

## Open questions

- Should `--open` dispatch ("a VS Code packet for me") take the packet automatically? That one *is* a request to work on it yourself. Proposal: yes, because the person asked for that packet to be theirs.
- Should a take expire? Proposal: no. Instead, the board flags a take that has been idle for a long time.

## Status

- 2026-12-19: plan written. No code changed.
