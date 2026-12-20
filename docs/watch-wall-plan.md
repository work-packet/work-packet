# Watch wall: many live packets at a glance

Status: **phase 1 built and committed (2026-12-09).** Phases 2–4 not started. See "Phase 1 as built" at the end.

## Goal

One page with a small window ("tile") for each packet I'm watching. Each tile shows:
- where the packet is in its plan;
- what it is doing now: the transcript and its processes;
- whether it needs me.

Most of the time I glance at it from across the room. Sometimes I zoom into one tile for detail, without leaving the wall.

## What exists today

- `/p/{project}/{wpid}/live` (`live.html`) shows one packet in full. `live.js` polls by fetching the whole page every 3 s and swapping `#main`.
- The data behind it:
  - `data.live()`: lease, steps, transcript feed, outline, questions, notes, `/proc`.
  - `data.outline()`: `done/total`, `segments`, and the `current` entry.
  - `data.activity()`: incremental parse of the transcript feed, cheap after the first call.
  - `procs.of_step()`: scans all of `/proc`. This is the expensive call. It returns `{"remote": host}` when the step runs on another node.
- Many-packet pages (`/` Watch column, boards, `/packets`) carry `card.running.now`, which is one line. None of them shows plan progress.
- Preferences are only stored in the browser (localStorage). There is no server-side store per user.

Putting N copies of the live page on one screen, each polling as it does now, would do N full renders and N `/proc` scans every 3 s. So the wall needs its own data path.

## Layouts considered

| Option | Good for | Weak at |
|---|---|---|
| **A. Grid of tiles with semantic zoom** (recommended) | Monitoring from a distance; each packet has its own fixed place; zooming in without leaving the page | Space per tile is limited |
| B. Expanding rows, like a mission-control list | Dense; scales to 20+ packets | Weaker at a glance; harder to see "where in the plan" |
| C. Swimlanes: one row per packet, steps laid out on a time axis | Seeing pace, stalls and retries over time | Shows little about what a packet is doing right now |

I recommend A. B is a fallback for "too many tiles". C could come later as a second view of the same watch set (phase 4).

## Design

### The watch set

- **Watch** toggle (eye icon) on:
  - the packet page's action bar;
  - the live page;
  - board cards;
  - rows on `/packets`.
- The set is stored in localStorage (`wpk.watch`), like other dash preferences.
- The URL also carries the set (`/watch?w=<wpid>,<wpid>`). That way a layout can be bookmarked or sent to someone, and opening such a link loads it into the set.
- **Auto mode** is **on by default** and can be switched off in the header.
  - It includes every running packet, plus every packet that is waiting on me.
  - Packets I watch explicitly stay even when idle.
  - Packets added by auto mode drop off 10 min after they stop running, unless I pin them (eye icon on the tile). A project stays as long as the runner will take one of its packets again (RUNNABLE or SLEEPING, not being paused): between steps, waiting on a retry or a wake. A sleeping tile shows its scheduled resume, e.g. `wakes 14:05 (in 2h 5m)`.
- **Finished packets I watch stay** on the wall as a grey "result tile" until I remove them (× on the tile, or "clear finished" in the header). See "Finished packets" below.
- A per-user set stored on the server is left for later. It is only needed if the same set should follow me across browsers.

### Semantic zoom: three tile levels

At each level the tile shows *different content*, not a scaled-down version of the same content.

**1. Glance (default, about 280×150 px, roughly 4–6 per row):**
```
┌─ fw-wb-dma-s5 ─────────────── a9550 ─┐
│ ● RUNNING  step 14·a2   12m  ▁▂▅▇▅▂▁ │  ← state, step·attempt, elapsed, activity sparkline
│ ▰▰▰▰▰▰▰▰▱▱▱▱  8/12                    │  ← outline segments (done/active/pending)
│ ▸ Hook DMA completion IRQ            │  ← current outline item
│ Bash: make -C sim test  (14s)        │  ← "now": last transcript event
└──────────────────────────────────────┘
```

Things meant to be seen from across the room:
- **Border colour by state:**
  - green: running;
  - amber: waiting on me (question or review);
  - red: failed, or stuck in retries;
  - grey: idle or done.
- **Pulse:** the tile briefly glows when a new transcript event arrives, so a busy packet looks busy.
- **Activity line (what kind of busy):** every running tile says *who* is working, not only whether something is. See "Activity kind" below. Only a tile where **neither** the agent nor its processes have done anything for 5 min dims, showing "quiet 7m". That is the "is it hung?" signal.
- **Attention badge:** shows the number of open questions and is clickable.
- **Sparkline:** transcript events per minute over the last 30 min, which shows the packet's pace.

**2. Detail (about 2× width, 2× height):**
```
┌─ fw-wb-dma-s5 ─ step 14·a2 ─ 12m ─ ctx 84k ─ $0.41 ───────────────────┐
│ PLAN                          │ FEED                                   │
│ ✓ Map DMA register block      │ 10:42 Read rtl/dma_ctrl.sv             │
│ ✓ Write descriptor ring model │ 10:42 Edit tb/dma_env.py (+31 −4)      │
│ ▸ Hook DMA completion IRQ     │ 10:43 Bash make -C sim test …          │
│ · Back-pressure test          │ 10:44 ✗ 2 failed, 41 passed            │
│ · Coverage closeout           │ 10:44 Thinking …                       │
│───────────────────────────────│────────────────────────────────────────│
│ PROCS  verilator 380% 2.1G · make 0% · python 12%       [▶ full live]  │
└───────────────────────────────────────────────────────────────────────┘
```
- **Plan:** the window of the outline around the current item (the last 2 done items, the current one, the next 2). It uses the `_outline.html` `line()` styling.
- **Feed:** the last 6–8 transcript events, in the compact form the live feed already uses. New events are appended as they arrive.
- **Processes:** the top 3 by CPU, on one line. A remote step shows "on a9550" instead.

**3. Focus (overlay or full width, one tile at a time):**
- The live page's content inside the wall: the full feed (with the log toggle), the process table, the step's TodoWrite tasks and DFM runs.
- Questions can be **answered here**, and notes queued.
- Esc goes back to the wall. The wall keeps polling behind the overlay.
- Implementation: load the existing `/live` content into a panel instead of redoing it. That means extracting a `live_body` fragment route that `live.html` also uses.

How to change level:
- Click a tile, or press Enter, to step up one level. The wall uses `+`/`−`. Esc steps down.
- **Global density:** "all glance" vs "all detail". The wall remembers each tile's level and the order of the tiles.
- **Moving tiles is required from phase 1.** See "Arranging tiles" below. A **sort-by-attention** toggle is also available: tiles that need me float to the top, then running, then idle. While it is on, it replaces my order. Turning it off brings my order back.

### Activity kind

The glance line and the border tell these cases apart, so a long sim doesn't look hung and a hung agent doesn't look busy.

| Kind | Signal | Tile shows |
|---|---|---|
| **Agent** | Transcript events arriving: the model is thinking, reading or editing | `◆ agent · Edit tb/dma_env.py · 4 ev/min` and a pulse on each event |
| **Process** | No new events, but a tool call is still open, or the step's child processes are using CPU | `⚙ verilator 380% · 9m` plus a CPU meter. The tile stays bright, and the meter fills instead of pulsing |
| **Waiting** | Blocked on a question, or pending/queued in the scheduler | `? waiting on you`, or `⏳ queued on slurm (c4-fast) 3m`. Amber or grey border |
| **Quiet** | None of the above for 5 min | dimmed, `quiet 7m · last: Bash make test` |

Where the numbers come from:
- **Agent:** the time of the last transcript event, plus the events-per-minute counter behind the sparkline. A `tool_use` with no matching `tool_result` yet means "a tool is running", and its name and how long it has been running show.
- **Process:** total CPU % of the step's processes, from the shared `/proc` scan on this machine, or from the step's `procs.json` snapshot on a remote node (see "Remote steps"). Glance tiles need this too, so the shared scan covers every running tile. It is cut down to one CPU number per step, and only detail tiles get the per-process list.
- The sparkline gets two layers: agent events (bars) and process CPU (a filled line). The last 30 min then shows at a glance whether the time went to agent work or tool runs.

### Finished packets

A finished tile should answer "did it work, and what did it produce?" without leaving the wall.
- **Glance:**
  - the outcome as a ✓/✗ banner (`COMPLETED`, `FAILED: exited 4 3 times`);
  - when it finished, and its total wall time and cost;
  - the final plan progress (`12/12`, or `9/12` and the item it stopped on);
  - the first line of the final step's summary.
- **Detail:**
  - the final step's whole summary;
  - the outline with its final states;
  - the files the packet's last step changed or produced (from the step record), each linked to the dash's file viewer;
  - for a failure: the error or reason and the last 5 feed events before it stopped.
- **Focus:** the packet's result or report page (Overview tab content) in the overlay, with the actions **Resume**, **Open packet** and **Remove from wall**.
- Data: `/watch.json` returns a `result` object for finished packets instead of `feed`/`procs`. It is computed once from the finished step record (already cached by `stepcache`) and never polled again.

### Arranging tiles

- **Drag and drop** with pointer events (not HTML5 drag-and-drop, which behaves badly on touch screens):
  - grab the tile's title bar;
  - the other tiles slide out of the way as a placeholder moves;
  - drop to place.
- **Resize** by dragging the tile's corner. It snaps between glance (1×1), detail (2×2) and a wide strip (3×1, for a long feed). That is the same as changing its zoom level.
- **Keyboard:** with a tile focused, `Shift+arrows` moves it and `+`/`−` changes its size. The wall always has a keyboard alternative to dragging.
- The order and the sizes are saved in localStorage (`wpk.watch.layout`: a list of `{wpid, size}`) and encoded in the shareable URL.
  - New auto-mode tiles are added at the end.
  - A tile that leaves and comes back keeps its last place, because the layout remembers wpids it has seen recently.
- **Layout only:** the grid uses CSS `grid-auto-flow: dense`, so mixed sizes leave no holes. Dragging stays predictable because the stored order is what gets laid out, and `dense` only fills the gaps.
- Keyboard: arrows move between tiles, `f` opens focus, `o` opens the full packet page.

### Data path

There is one batch endpoint for the whole wall. The tiles never fetch pages.

**`GET /watch.json?w=<wpid>,…&cur=<wpid>:<cursor>,…&procs=<wpid>,…`** returns one object per packet:
```json
{"wpid": "...", "name": "...", "project": "...", "state": "RUNNING",
 "step": 14, "attempt": 2, "since": "...", "host": "a9550",
 "outline": {"done": 8, "total": 12, "segments": [...], "window": [...]},
 "now": "Bash: make -C sim test", "last_event_at": "...",
 "questions": 1, "ctx": 84000, "cost_usd": 0.41,
 "feed": {"cursor": 9123, "events": [...]},
 "rate": [0,0,2,5,7,5,2,1],
 "procs": [...] | {"remote": "a9550"} | null}
```

How it stays cheap:
- **Feed cursors.** `data.activity()` already parses only appended bytes, so give it a "since cursor" mode and send only new events. The client keeps the last 8 (or the full feed in focus).
- **One `/proc` scan per poll, shared by all tiles.** A new `procs.of_steps([...])` reads `/proc` once and groups the processes by step. It is called only for tiles at detail or focus level (the `procs=` list). It runs every third poll (about 10 s), not every 3 s.
- **Outline:** re-read only when `state/outline.md` (or its pending copy) changes mtime. A small cache keyed by path and mtime does this, the same way `_kept_card` works.
- **Sparkline:** a counter of events per minute, kept beside the activity parse state, so no extra read is needed.
- **Poll timing:** 3 s while the page is visible. Polls pause when the tab is hidden, using the same rule as `live.js`. Packets that are not running get refreshed every 30 s at most.
- **Later:** an SSE stream (`/watch/stream`) could replace polling. It is not needed to start. With cursors, a batched poll is already small.

### Client

- A new `watch.js` renders the tiles from the JSON. This is vanilla JS, `script-src 'self'`, and no new library.
  - Rendering client-side is a change from the live page's full-page swap. It is what makes the pulse, the appended feed and per-tile zoom work without the whole page flashing.
- Styles go in a new `watch.html` and use the existing CSS variables, so dark and light themes come for free.
- The layout is a CSS grid: `repeat(auto-fill, minmax(280px, 1fr))`. Detail tiles span 2×2, and focus is an overlay.
- On a phone it is one column, glance level only, and tapping a tile opens focus.
- The live-toggle rule from `live.js` (pause polling while text is selected or a form is being edited) is reused so answering a question inline is never interrupted.

### Remote steps

- **Transcript and outline:** they live in the packet directory, so they work from any node on the shared filesystem.
- **Processes on slurm nodes:** these are not visible today. Two options for later:
  - **(a)** The step's wrapper writes a small `procs.json` snapshot into the step folder every 10 s while the step is running. The dash reads that file. This is cheap and needs no new daemon. **Recommended.**
  - **(b)** A per-node agent that the dash can query. This is heavier.
- Until then, a remote tile shows the host and the CPU time / wall time from scheduler events.

## Phases

1. **Wall at glance level.**
   - Watch toggle, `/watch` route, `/watch.json` (without procs or feed), tiles with state colours, stale dimming, an attention badge and outline segments.
   - Auto mode, on by default.
   - Drag to reorder, keyboard moves, layout saved in localStorage and the URL.
   - Activity kind (agent / process / waiting / quiet) using the per-step CPU total from the shared `/proc` scan.
   - Finished tiles at glance level (outcome, summary line, final progress).
   - Tests: the JSON shape and a template render.
2. **Detail level.**
   - Feed cursors in `data.activity()`, the outline window, the per-process list for detail tiles, the two-layer sparkline and the pulse.
   - Corner-drag resize.
   - Finished tiles at detail level (whole summary, files produced, failure context).
3. **Focus level.**
   - Extract the `live_body` fragment, overlay, answer questions inline, keyboard navigation, sort by attention.
   - Finished packets in focus: the result page in the overlay with Resume / Open / Remove.
4. **Remote and polish.**
   - `procs.json` snapshots from remote steps. These are needed for the "process" activity kind on slurm nodes. Until then, a remote step with an open tool call shows `⚙ <tool> on a9550 · 9m` without CPU.
   - Optional browser notification when a tile turns amber or red (`notify.js` already exists).
   - Swimlane view (option C) as a second tab of the same set.

## Decisions (2026-12-08)

1. Auto mode is **on by default**.
2. Finished packets I watch **stay** on the wall, and their result can be checked inline (see "Finished packets").
3. Dim after **5 min**, but only when there has been neither agent nor process activity. Tiles show *which kind* of activity is going on (see "Activity kind").
4. The `/` overview's Watch column stays as it is for now. It links to the wall, and we decide later once the wall is in use.
5. Tiles can be **moved interactively** (drag and keyboard) from phase 1 (see "Arranging tiles").

## Phase 1 as built (2026-12-08)

Files:
- `dash/wall.py`: tiles, auto mode, activity kind, CPU sampling (`Cpu`).
- `procs.of_steps()`: one `/proc` pass for many steps; `of_step()` now calls it.
- `data.activity()`: a per-minute event counter (`rate`), from the transcript lines' timestamps.
- `app.py`: `GET /watch` and `GET /watch.json?w=&auto=1`; "Watch wall" in the jump box.
- `templates/watch.html`, `watch.js` (loaded on every page, for the Watch buttons).
- Watch buttons: the packet page's action bar and the live page. Links: the side nav and Home's Watch column.
- Tests: `tests/test_dash.py` (`test_watch_wall_*`, `test_wall_activity_kind`), `tests/test_procs.py::test_of_steps_one_pass_for_many`.

Where it differs from the design above:
- **A tile is a project, not a wpid.** The set holds project names (`/watch?w=fw-wb-dma-s5,…`). A tile follows the project's running packet, else its root, the same way the board card does.
- **Auto mode** takes running projects, projects asking a question, projects with a packet due to run again (RUNNABLE or SLEEPING and not being paused), and anything that stopped in the last 10 min. Finished work waiting for review is left out: on a real home it was ten grey tiles that crowded out the live ones.
- **A sub-agent call** (`Agent`/`Task` tool still open) counts as agent activity ("sub-agent: <description>"), not process.
- **CPU %** leaves out the model's own process (the root PID), so it measures the tools. It needs two passes, so a new tile shows no figure for about 10 s. Passes are at most every 9 s (`SCAN_S`), whatever the number of open walls.
- **No `procs=` parameter or feed cursors yet.** Phase 1 tiles need only the CPU total and the last event, so `/watch.json` returns those; the per-process list and cursors come with detail tiles (phase 2).
- **Taking a tile off** (× or `x`) hides an auto tile until its packet moves on (another step or state); for a watched one it also leaves the set. "Clear finished" does the same for every finished tile.
- Not in phase 1: Watch buttons on board cards and `/packets` rows; resize and `+`/`−`; the outline cache by mtime (the outline is read each poll; it is small).
