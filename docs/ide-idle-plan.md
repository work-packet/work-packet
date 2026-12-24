# An idle IDE gives its slot back

With a batch backend, web VS Code runs in a scheduler job and holds a slot
(docs/scheduler.md §8). On 2026-12-06 four IDE jobs filled a 4-job pool and
fw-wb-dma-setup waited behind them for most of an hour. Three things went wrong:

1. **"Idle" meant "no tab connected".** VS Code's WebSocket carries
   heartbeats, so a forgotten tab (a background tab, a laptop left open)
   kept its job until the 8 h `run_limit`. Every message, heartbeats too,
   reset the idle clock.
2. **A closed tab waited `[ide] idle_minutes` (60) before the job ended.**
3. **A tab still open brought a stopped IDE back.** After `scancel`, the
   tab's reconnect asked for a new job within 3 s, and took the slot again.

## The rules

*Revised 2026-12-06* (below: what changed and why). An IDE job is **in
use** while any of these holds:

| Signal | Where it is seen | How |
|---|---|---|
| **A tab is open** | the board | a script in the workbench page (`ide_idle.js`) beats every 30 s to `__wpk/active`, in front or not (a browser slows a background tab's timers to once a minute at most), and at once when the tab comes to the front or back online |
| **Work in its terminals** | the compute node | `ide_job` sums the CPU time of the server's processes that have a terminal, and of agents (claude, codex) anywhere under it, every 30 s; more than 5% of a core is work. It writes `ide/servers/<key>/work` |
| **A forwarded page used** | the board | as before (`forwarded`) |

It stops when **no tab has beaten and nothing worked for `[sched.ide]
closed`** (default `10m`): a closed tab, a computer asleep, off the
network. Ten minutes covers a reload, a short sleep, a board restart and a
throttled background tab. Whether anyone types in it does not matter.

A tab whose page has no beat (loaded before the beat) counts as in use
while its WebSocket is connected. Work in a terminal keeps it with or
without a tab: a simulation left running is not lost because its tab was
closed.

`[sched.ide] run_limit` (default `24h`) is the job's batch time limit, a
backstop only.

### What changed on 2026-12-06, and why

The first rules stopped an IDE after 30 min with tabs open but **no input**
(with a 2-minute banner), and 5 min after the last WebSocket closed. In a
day of use they ended six sessions someone was in: reading code, or waiting
on `claude` in a terminal (an agent waiting on the model uses almost no
CPU, so it is not "work"). A board restart drops every WebSocket, so the
"no tab" clock could start while the tab was still open. Two more causes
ended sessions the same day, not idle at all:

- IDE jobs got the *step* time limit (2 h 05), because the documented
  `run_limit` default was never applied. Now `24h`.
- A `look` job had 4G; VS Code, its extensions and a claude session passed
  it (OUT_OF_MEMORY). `look` is now 6G.

And on a batch backend an IDE job no longer holds a pool slot at all
(docs/scheduler.md §8): it is submitted at once and pends only when the
batch system pends it, so idle IDEs no longer keep agent steps waiting.
That was the reason for stopping them hard.

## Stopped means stopped

When an IDE job ends for any reason other than a start (idle, Stop, the pool
page, `scancel`, `run_limit`), `ide/servers/<key>/stopped.json` records
why. While it is there, only **you** start it again:

- a page load you made (a link or a reload: `Sec-Fetch-User: ?1`);
- the **Start it again** button on the "VS Code was stopped" page, which
  is what a tab's reconnect, an automatic refresh or a request with no
  fetch metadata gets;
- Restart on the not-answering page.

A WebSocket (VS Code reconnecting) never starts it. Starting removes the file.

## Stop on the pool page

`/sched`'s jobs table: an IDE row shows its target and a **Stop** button
(the `cancel` permission). It ends the job now and records why.

## Status

- [x] Plan (this file)
- [x] `ide_job`: the work sampler, `work` file
- [x] Board: input beat endpoint, `ide_idle.js`, banner
- [x] Board: the idle rules in `JobBackend`; `[sched.ide] idle`, `closed`
- [x] `stopped.json`: written on every IDE job end; only you start it again
- [x] Pool page Stop button
- [x] Tests, docs/scheduler.md §8
- [x] 2026-12-06 revision: tab liveness (beat) replaces input; `idle` and the banner removed; `closed` 10m; `run_limit` 24h; `look` 6G; batch IDEs outside the pool
- [x] Live: `/packets/opt/wpk-venv` reinstalled from 6d7072e (2026-12-08)
- [ ] Live: restart wpkd (`wpk serve`, running since 2026-12-05)
