# Dash scan cost: what the main pages read, and how to read less

Written 2026-12-05. Measured on a9550 against the live home. The tools and how to rerun them are in `tools/dash-scan/`.

## Status (2026-12-05): E, A and B built, uncommitted; C dropped; F and D not started

- [x] **E. Fixes inside a build.**
  - `fsutil.CACHE_MAX` raised from 16,384 to 65,536.
  - A config file is validated once while it is unchanged (`registry._read_config`).
  - A per-build memo (`data._per_build`) reads `[ide]` and `requests/` once per build.
  - `tokens.board` reads the ledger once, through `tokens.gone_by_project`.
  - `history.connect` runs its schema statements once per process for each database.
  - Each step record says whether `report.md` exists, so `tasks()` stops probing for it.
- [x] **A. Finished steps are read once.** `src/work_packet/stepcache.py`.
  - Used by `data.steps` and `stats.packet_steps`.
  - Kept in memory and in `state_dir/board.db`, which only the state host writes.
  - A step counts as final when it is committed (its number is at or below status `step`) or when it is a failed attempt marked `failed`.
  - The sweep re-checks 200 records per build (Q3).
- [x] **B. Kept cards.** `data._kept_card` / `card_signature` / `_home_sig`.
  - A project's `(nodes, card)` is reused while the stats still match, for at most `CARD_TTL_S = 60`.
  - Per packet: `status.md`, `journal.jsonl`, `steps/`, `.lease`, `.pause`, `memento.md`, `report.md`.
  - Per project: `project.toml`, `kickoff.md`, `prompt.md`, `presence/`, `jobs/`, the plan card, `runs/`.
  - For the home: `config.toml`, `requests/`, `milestones/` (and each board's folder), `ide/sessions`.
  - A project with a running step is rebuilt on every build. `board_changed()` clears every kept card.
  - Anything a card shows that isn't in the signature catches up within 60 s. Examples: a job whose process died, presence ageing out, relative times.
- **C dropped.** Built, then removed: once B was in, a warm build took 7 ms, so reusing a whole board for 3 s saved almost nothing and showed CLI changes late. ETag/304 wasn't done either; it would only save sending the page.
- [ ] F (done packets off `/`). Not started: with B a done packet costs about 15 stats a build, so this is now a UI question, not a speed one.
- [ ] D (push invalidation over the channel). Later.
- **Tests:**
  - `tests/test_stepcache.py` (5). `tests/conftest.py` clears both caches after each test.
  - `test_server.py::test_get_routes_change_nothing` now ignores `board.db`, the one file a GET may write.
  - `test_boards.py`'s stub `project_steps` takes `gone`.

**After** (a9550, live home, read-only sandbox, same method as below):

| | before | after |
|---|---|---|
| warm `data.board` | 0.16–0.24 s, about 21.5k stat + 2.1k open + 1.3k getdents | **0.007 s, about 2.0k stat, 7 open, 5 getdents** |
| warm `GET /` | 0.52 s, 48k file calls | 0.14 s, 5.0k |
| warm `GET /b/main` | 0.25 s, 26k | 0.09 s, 3.1k |
| warm `GET /attention.json` | 0.18 s, 25k | 0.02–0.03 s, 2.0k |
| first `data.board` in a new process | 0.96 s | 0.70 s (the sandbox can't write `board.db`, so every step is still read once) |

- Not measured: a wpkd restart with `board.db` filled. Expect the first build to read packets' status and journals but no finished step.

## Summary

Every board build re-reads every step directory of every packet. A build also runs in full on every poll:
- `live.js` reloads `/` or `/b/<board>` every 10 s for each visible tab.
- `notify.js` fetches `/attention.json` every 30 s.

Nothing is kept between builds except parsed file contents (`fsutil.cached`), and even those cost one `stat` per file per lookup.

The cost therefore grows with the total number of steps, not with what changed. On a filer, each open is at least one round trip (NFS close-to-open consistency forces a GETATTR), and each probe for a missing file is a LOOKUP round trip.

The fix has three parts, in this order of payoff:
1. Treat finished steps as immutable, and keep their summaries on local disk.
2. Skip packets that haven't changed, using a cheap per-packet signature.
3. Keep the built board between polls, and answer "nothing changed" cheaply.

## What was measured (a9550, 2026-12-05)

**Home size**
- 81 projects (46 on `/packets`, 34 on local `/home`) and 81 packets (68 open, 9 done).
- **4,047 step directories** holding 27.7k files, 184k files in the run directories, and 826 MB of transcripts.

**Timings and file syscalls per request** (warm means the OS cache is warm)

| Request | warm | stat | openat | getdents |
|---|---|---|---|---|
| `GET /` | 0.52 s | 34.8k | 11.3k | 1.8k |
| `GET /b/main` | 0.25 s | 21.8k | 2.7k | 1.4k |
| `GET /attention.json` | 0.18 s | 21.5k | 2.1k | 1.3k |
| `data.board`, first run with the OS cache cold | **52 s** | | | |
| `GET /`, new process | 12.6 s | | | |

- One open tab on `/` comes to about **5,600 file syscalls a second**, all the time.
- No subprocess (git or other) runs on these paths.
- `/packets` here is loopback NFS, so a corporate filer, where each round trip costs 0.3–2 ms or more, would make the warm numbers several times worse. The cold case (52 s) is what a dash restart or a cache flush looks like there.

## Where the reads come from

`board_of()` (`dash/app.py:240`) runs `data.board` (`dash/data.py:610`). The table lists the main per-packet costs, largest first.

| # | What | Where | Per | Notes |
|---|---|---|---|---|
| 1 | `steps()`: listdir `steps/`; for each step `meta.json`, `summary.md`, then `result.md` or `pending-memento.md` | data.py:96-148 | **step** | About 4 stats per step on every build. A finished step's files don't change, but are re-checked every 10 s. |
| 2 | `tokens.board` → `stats.collect` → `packet_steps`: `meta.json`, `result.md` frontmatter, and **uncached opens of `ctxhook.fired` and `state.diff`** (mostly missing) | tokens.py:439, stats.py:99,181,207,223 | step | `/` only. 8.1k of its 11.3k opens. `_fill` may also rewrite `meta.json`, a write inside a GET. |
| 3 | `ledger.db` opened about 84 times (`gone_steps` per project, `_stale_store` scanning the usage directory) | ledger.py:310,446 | project | `/` only |
| 4 | `waits` → `requests.entries`: every `requests/*.json` in the home | data.py:340, requests.py:127 | project | cost is projects × requests |
| 5 | `presence` listdir plus JSON (about 4×), `jobs` listdir plus `job.json` (2×) | data.py:386-433, presence.py:92, jobs.py:132 | project | the same directory is read several times in one build; presence **unlinks** stale records during a GET |
| 6 | `config.toml` merged and validated about 409 times | data.py:379,644 | card | the file is parsed once (cached), but the merge and validation repeat |
| 7 | `status.md`, `journal.jsonl`, `.lease`, `.pause`, `project.toml` (3×), the `.wp.md` card | views.py:29, data.py:71-161,943 | packet | parsing is cached; each file still gets a `stat` |
| 8 | `archived.entries`: history.db DDL plus `INSERT OR IGNORE` | archived.py:102, history.py:94 | build | a write on every GET |

**What is already cached, and the gaps**
- **`fsutil.cached`** (fsutil.py:77): keeps parsed contents while (mtime, ctime, size, inode) match. Gaps:
  - It still calls `stat` on every lookup.
  - It doesn't cover `isfile` probes, listdirs, `stats._read`, requests or job files.
  - **It is an LRU capped at 16,384 entries** (fsutil.py:71), and one build already uses 12.6k. At about 5,200 steps a sequential build evicts everything it needs, so every build becomes a cold re-read: a sudden fall from 0.2 s to about 1 s or more locally, and far worse on NFS. At the current growth rate this is near.
- **`board_of` single-flight** (app.py:223-255): only requests that arrive while a build is running share it. Nothing is kept afterwards. `board_changed()` is called only for actions taken in the dash, never for CLI or runner writes.
- **The SQLite databases on local disk (`state_dir`)** are barely used by the dash:
  - `index.db` is used by the CLI only.
  - `ledger.db` `step` has a row for every step (cost, tokens, start/end, model, worker, item) and could answer most of #1 and #2. It lacks: the outcome, the summary's first line, context base/peak/calls, why a step failed, `diff_lines`, whether a hook fired, resume/route, and `api_s`.

## Suggestions

### A. Finished steps are immutable, so cache them for good (biggest win)

A step directory that has committed (or failed and been superseded) doesn't change. Today it costs about 5 calls per step on every poll, and 4,000 of the 4,047 steps are finished.

- Add a **step summary record**. It holds what `data.steps`/`_item` and `stats.packet_steps` derive: outcome, the summary's first line, the result frontmatter, the meta fields, `ctxhook.fired`, `diff_lines` from `state.diff`, and whether `report.md` exists.
  - wpkd writes it itself, the first time a build sees the step finished: it reads the step's files once, as today, and stores the result. No runner change and no new spool kind are needed. Steps from other hosts and from older venvs are covered, and the first build after an upgrade is the backfill.
  - Store it in a new `board.db` in `state_dir`, on local disk. It is a disposable cache with a schema version: delete it and it rebuilds (see Q1).
- In the dash, keep in memory `{(packet, step_no): record}`, loaded from `board.db` at startup. Read files only for the **running** step and for steps with no record yet.
- With this, a cold start reads one database instead of 27k files: the 52 s case becomes about a second. A warm build drops from about 20k stats to roughly (packets × a few) plus the live steps.
- To check: anything that changes a finished step's files later must invalidate its record, by rewriting it or deleting it so it is re-derived. Known cases:
  - `stats._fill`'s `meta.json` rewrite, which should move to step end anyway.
  - The read marker for `report.md`.
  - Retries or resumes that reuse a step number, if there are any.

### B. A per-packet signature, so unchanged packets are skipped

For each packet, cache the built card(s) along with a signature made of cheap `stat`s:
- `status.md`
- `journal.jsonl`
- the `steps/` directory (its mtime changes when a step is added)
- `.lease`
- the live step's directory, if any

If the signature matches, reuse the card. Stopped packets (32 PAUSED, 32 COMPLETED and 9 done here) then cost about 5 stats each, and a `stat` is often served from the NFS attribute cache without a round trip, which an `open` is not.

Running packets still rebuild, but with A in place that is just their live step.

The card also depends on project-level inputs:
- `project.toml`, the `.wp.md` card
- the `presence/` and `jobs/` directories
- `requests/`
- `config.toml`

Fold their signatures into a **project signature** checked once per project per build, not once per card.

### C. Keep the board between polls

- Keep the last built board and its generation number. A build becomes: check the signatures (B), rebuild only the cards that changed, and bump the generation if anything did.
- Serve `/attention.json` and the polled pages with an ETag made from the generation. The browser's 10 s reload then usually costs one round of signature stats and a `304`. `live.js` already reloads only while the tab is visible, so it needs no change beyond honouring the `304`.
- Several tabs and boards share one build every few seconds at most, rather than one each per poll. A minimum of about 2–3 s between builds makes tab count irrelevant.

### D. Push invalidation instead of polling for change (later)

wpkd can't use inotify for writes made on other hosts over NFS. But it now has the step channel (`dash/channel.py`, `docs/dfm-relay-plan.md`), and every write that matters comes from a runner, the CLI or the spool.
- Send a one-line `{"changed": wpid}` over the channel from the runner, on status transitions and at step start and end.
- The CLI and the spool's ingest already go through code wpkd can see, so they call `board_changed(wpid)` directly.

The signature check from B stays as a backstop at a slow interval (about 60 s) for writers that don't signal: an older venv, manual edits. This turns "is anything different?" from O(packets) stats every poll into zero, until something says it changed.

### E. Cheap fixes inside the current build (do first, small)

- **Memo for the length of one build:** compute these once per build instead of once per card or per project:
  - the merged and validated config (#6)
  - `requests.entries(home)` (#4)
  - the `presence/` and `jobs/` reads for each project (#5)
  - `project.toml` lookups (3× per card)
- **Fewer probes for missing files:** for each step, one `listdir(steps/NNNN)` (a single READDIR) followed by set membership replaces 4–6 `isfile`/`open` probes, most of which fail. On NFS, a failed LOOKUP still costs a round trip, and `lookupcache` often doesn't keep negative entries.
- **`tokens.board`:** read `ledger.db` once per request rather than about 84 times, and take the per-step fields from it rather than from files. A step's `ctxhook.fired` and `state.diff` get read at most once, then go into the record from A.
- **No writes in GETs:**
  - Move presence pruning to wpkd's periodic tick.
  - Move the history.db DDL to `history.connect`, once per process.
  - Move `stats._fill`'s `meta.json` rewrite to step end, or to the backfill.
- **`fsutil.CACHE_MAX`:** until A lands, set it from the home's size (for example 4× the step count), or raise it to 100k, so the LRU cliff above doesn't hit first. It holds small parsed objects, so memory isn't the limit.

### F. Keep finished packets off the hot path

Done packets (and possibly COMPLETED ones untouched for N days) don't need to be built for `/` at all. Show them from the `history.db` rows on the history pages only. This bounds the main page by *active* work, however long the home has been in use.

## Suggested order

1. **E** (small, local changes, no format change), and raise `CACHE_MAX` now.
   - Expect a warm `/` to drop from 34.8k to about 15k syscalls.
2. **A**: the step summary record, the backfill, and running-step-only reads.
   - This removes the O(steps) term and fixes the cold start.
3. **B + C**: packet signatures, the kept board, and ETag/304.
   - Polls then cost O(packets) stats, and usually nothing else.
4. **F**, then **D** when the channel carries more than DFM events.

Measure each step with `tools/dash-scan/` and record the numbers here. The targets for a home this size:
- warm `/` under 1k file syscalls
- a cold start under 2 s on a9550

Run the same measurement on p5810 (FS-Cache over the network) as the stand-in for a corporate filer.

## Open questions

- **Q1. Where do step summary records live?** Recommended: **a new `board.db` in `state_dir`, filled by wpkd itself.**
  - An earlier draft said `ledger.db`, because it already has a row for every step. But those rows are written by `ledger_collect`'s scan of Claude transcripts (`ledger_collect.py:131`), not by the runner, so there is no existing write path to reuse.
  - `ledger.db` is also a record (its read cursors and dedup aren't cheap to rebuild), while step summaries are derived from files and can always be rebuilt. Keeping the cache separate means it can be deleted to recover from a bug or a schema change.
  - Filling it from wpkd, rather than from the runner over the spool, needs no change to `wpk step`. It also covers older venvs on other hosts.
  - The cost: the first build after the upgrade (or after deleting `board.db`) is the slow one, once.
- **Q2. Should done packets leave `/`?** Recommended: **yes for done packets; leave COMPLETED and PAUSED ones on `/` for now.**
  - Done packets would move to a "recently finished" list drawn from `history.db`, and boards that pin a packet still show it.
  - Once A to C are built, a stopped packet costs about 5 cheap `stat`s a poll, so F is about keeping `/` readable more than about speed.
  - Hiding COMPLETED packets as well is a UI decision to take after seeing the faster page.
- **Q3. Are finished steps really immutable?** Recommended: **don't check them on every poll; sweep them slowly instead.**
  - Known later writes:
    - `stats._fill`'s `meta.json` rewrite, which should stop when the GET writes are removed (E)
    - the read marker for `report.md`, which should move into the packet's state rather than the step
    - any retry that reuses a step number, still to confirm
  - Keep each record's signature (the step directory's mtime plus `meta.json`'s), and have wpkd re-check finished steps in a background sweep every few minutes, a bounded slice at a time. A late write then shows within minutes, and polls never pay for the check.
