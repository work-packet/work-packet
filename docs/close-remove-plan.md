# Closing and removing packets: plan

Status (2026-11-19): **v1 built, not committed.** The CLI and the board both work; see
[Built](#built-2026-11-19) for what changed from this plan and what is left.

## Where things stand today

A packet's life ends in one of three ways today, and none of them is a real "close":

| Today | What it does | What's missing |
|---|---|---|
| `wpk done` / `drop` (and the card's Done column) | Sets `lifecycle`, pauses the runner. The packet stays registered and on its board. | It never leaves the board. |
| `wpk rm` | Deletes `~/.work-packet/projects/<name>.toml` only. | No checks. No history harvest. The packet **vanishes from the dashboard**, because `archived.entries` walks the registry. |
| Split "Remove its folder" | Saves the journal, runs `git worktree remove --force`, unregisters. | `--force` with **no dirty check**. Only works for splits. |

There is no general check for outstanding work. The signals exist but are spread around:
- `workspace.dirty`
- `deliver.push`'s `rev-list` count
- the lease
- `jobs.live`
- `presence.live`
- `questions.of_packet`
- `ide_sessions`
- `ide_stranded`
- `ShellManager.of_project`

Nothing records whether wpk *made* a packet's folder or adopted one the user already had. `make` knows this while it is creating the folder, then drops it.

## The three paths

```
wpk outstanding <packet>       # report outstanding work; changes nothing
wpk close  <packet>            # check → harvest → off the board; files stay
wpk close  <packet> --delete   # check → harvest → off the board → delete the folder
```

Each path is a dashboard feature as much as a CLI one: see [Dashboard](#dashboard). The CLI and the dashboard both call the same `closeout` module, and each step below ships both together.

### 1. `wpk outstanding`: outstanding work

(`wpk check` was taken: it validates the packet format.)

This is a single function, `closeout.check(entry) -> Findings`, and every caller uses it: the CLI, the dashboard panel, `close`, and split removal. Each finding has a kind, a severity, a message and, where it applies, a fix hint.

Two severities:
- **busy**: something is still live. Closing now would interrupt it.
- **unsaved**: deleting the folder would lose this work.

| Finding | Severity | Source |
|---|---|---|
| A step is running or the packet is leased | busy | lease (`split._busy`) |
| Queued or scheduled work, wake timers | busy | scheduler / `jobs.live` |
| An attached session, VS Code tab or browser shell | busy | `presence.live`, `ShellManager.of_project` |
| A stranded VS Code server | busy (can be cleaned up) | `ide_stranded.for_packet` |
| Open questions | busy | `questions.of_packet` |
| Open child packets (dispatched from this one) | busy | origin `by="packet:<wpid>"` |
| Lifecycle still `open` | warn | `views.lifecycle` |
| Changes not committed (tracked files) | unsaved | git status, per repo |
| Untracked files that aren't ignored | unsaved | git status |
| Commits not on any remote: a branch ahead of its upstream, or a branch with no upstream that holds commits found on no remote | unsaved | `git for-each-ref` + `rev-list --not --remotes` |
| Stashes | unsaved | `git stash list` |
| Folder is not under git at all | unsaved ("no copy elsewhere") | — |

**Repos.** `check` walks every git repo under the packet folder. That covers the top level, nested ivpm `packages/*`, and legacy `work/*` worktrees. A clone from ivpm is usually several repos, so checking only the top level would miss work. Detached HEADs count as "commits not on any remote" when HEAD is not on a remote.

**Plain folders.** Packets don't have to be git repos. For a plain folder, `check` can only report the "busy" findings plus one fact: there is no copy of these files anywhere else. It does not try to guess whether the work is "saved".

**Output.** Plain text by default, `--json` for the dashboard and scripts. The exit code is 0 when clean, 1 when only warnings, 2 when anything is busy or unsaved. That way `wpk outstanding X && …` is useful.

There is also a board-wide form: `wpk outstanding --board <b>` (and `--all`). It prints one line per packet. This is the "what have I left lying around" view, and the dashboard can show the same thing as a column or filter.

### 2. `wpk close`: off the board, files stay

The steps:

1. Run `check`.
   - Any **busy** finding refuses, unless `--stop` is given. `--stop` cancels queued work, ends attached shells, cleans stranded IDE servers, and withdraws open questions with a journal note.
   - **unsaved** findings are printed but don't block, because the files are kept.
2. If the lifecycle is still `open`, mark it `done`. `--drop` marks it `dropped` instead.
3. `history.harvest` the run, so the packet's past survives even if the folder is later moved or deleted by hand.
4. Move the registry entry from `projects/<name>.toml` to `closed/<name>@<closed-ts>.toml`.
   - The record keeps the path, board, origin, closing time, and the `check` summary taken at close.
   - The timestamp suffix frees the name for reuse.
5. Write an `admin` journal record (`closed`, with the findings) before moving the entry.

**History stays navigable.** The archived view and history pages read `closed/` as well as `projects/`. A closed packet:
- leaves every board column and active view;
- still appears in history, stats and the token ledger;
- opens read-only, using the existing `ArchivedReadOnly` path.

**Undo.** `wpk reopen-closed <name>` (and a button on the history page) moves the record back, if the folder still exists.

**`wpk rm`** becomes `close` without the lifecycle change. It still harvests, so `rm` can no longer erase history by accident. Its old behaviour, unregistering only, moves to `rm --forget`.

### 3. `wpk close --delete`: off the board and delete the folder

These are the same steps as `close`. In addition:

- Commits on no remote are saved as a `git bundle` in history first (Decision 3), so they don't block.
- Any other **unsaved** finding (uncommitted or untracked files, stashes, a folder with no git repo) refuses, unless `--force` is given.
  - The dashboard instead shows the findings with a checkbox: "I understand these will be lost".
  - For a plain folder with no git repo, deleting always needs that explicit confirmation.
- **Ownership gate.** wpk deletes only folders it made. A folder the user adopted "as it is" is never deleted. `close --delete` refuses and says so, and the user deletes it themselves. Packets made before the ownership marker existed are treated as adopted.
- **What gets deleted:**
  - A git worktree: `git worktree remove`, without `--force`, after the check has passed. Then the branch, with `branch -d`, but only if it is merged or pushed.
  - Anything else: `rmtree` the folder.
- **Order:** harvest first, then delete, then record. The `closed/` record notes `deleted=<ts>`, so history shows "folder deleted" and doesn't offer a reopen.

**Splits.** `split.remove` becomes a thin call into this path. It gets the dirty check it lacks today, and drops `--force` unless the user forces it.

## Dashboard

Today's dashboard has **Mark done / Drop / Reopen** on the packet page, **Done** on overview items and cards, and dragging a card to the Done column. All of them stay as they are: *done* still means "finished, still on the board". **Close** is a separate, later step, and it always goes through one page.

### The close page: `GET /p/{name}/close`

Every dashboard path that closes or deletes a packet ends here. It is a full page, like `compose`, not a modal, so it can hold a long list of findings and you can link to it.

```
Close  fw-hdl-xls-adapter                         board: main · done 4 days ago
Folder ~/work/fw-hdl-xls-adapter   made by wpk (clone)            checked 12s ago [Re-check]

Busy — closing now would interrupt these
  ● VS Code session attached (desk-2)                       [Open] [End session]
  ● 1 queued step (scheduled 09:00)                         [Cancel it]
Unsaved — deleting the folder would lose these
  fw-hdl/            branch wpk/xls-adapter   3 commits on no remote   [Push…] [Shell]
                     2 files changed  ▸ show
  packages/zuspec/   clean
Notes
  ○ lifecycle: done

Note for the journal  [_______________________________]

[Close]   keeps the folder; leaves the board; stays in history       (disabled: busy)
[Stop everything and close]
[Close and delete folder…]
   ☐ I understand 2 changed files will be lost   (3 commits on no remote are kept as a bundle)
```

**Header.** Shows:
- the folder path;
- board and lifecycle;
- ownership: *made by wpk (clone / new folder / dispatched)* or *adopted*;
- when the check last ran.

**Findings.** These come from `closeout.check`, grouped as Busy / Unsaved / Notes, with one row per git repo. A finding that has a fix gets a button for it, wired to endpoints that already exist where they can be:
- end a session or shell (`ShellManager.close_project`, the presence/IDE routes);
- cancel queued work (the scheduler cancel that `act` already does);
- clean up a stranded VS Code server;
- **Answer** for an open question, which links to the answer form.

The Unsaved rows can't be fixed by wpk, so they offer **Shell** (a browser shell opened in that repo) and **Push…**. Push runs `git push` on the branch, but only when it already has an upstream.

**Actions.**
- **Close** is disabled while anything is busy.
- **Stop everything and close** is the dashboard form of `--stop`. It has its own confirm, which lists what it will stop.
- If the packet is still open, a done/dropped choice appears above the buttons.
- **Close and delete folder…**:
  - For an *adopted* folder it is hidden and replaced by "wpk didn't make this folder, so it won't delete it". The page shows the path to delete by hand.
  - With unsaved findings, it needs the acknowledgement checkbox, and the checkbox states the counts.
  - For a folder with no git repo, the checkbox reads "these files exist nowhere else".

**Stale-check guard.** The form posts back a fingerprint of the findings it showed. `POST /p/{name}/close` runs the check again, and refuses with "something changed since you looked" if the fingerprint differs. That way nothing gets deleted that became dirty after you read the page.

**After closing.** You go to the closed packet's page with a flash message: "Closed · [Reopen]". If the close came from a board, you go back to that board.

**Long deletes.** Deleting a large clone runs as a dashboard task (the existing task machinery). Until it finishes, the card shows *closing…*. A failure leaves the record "closed, folder kept" and shows the error.

### Ways in

| Where | What it gets |
|---|---|
| Packet page (root) | **Close…** next to Mark done / Drop / Reopen. It shows whatever the lifecycle is, and is disabled while a step runs, as the others are. |
| Board card menu | **Close…** |
| Board **Done** column header | **Close clean (N)**: closes every done packet in the column whose cached check is clean, after one confirm that lists them. Dirty ones stay, each with a chip. |
| Overview attention list | A new **Ready to close** item for done packets with a clean check, with a one-click Close. Done packets with unsaved work get a **Done, not pushed** item that links to the close page. Both are snoozable like the other items. |
| All packets (`/packets`) | Bulk **Close**. It closes the ticked packets that are clean and not busy, and reports the rest per packet ("skipped: 2 commits on no remote"), using the existing bulk result lines. There is **no bulk delete**: deleting is always one packet at a time, on its close page. |
| Project page, split rows | "Remove its folder" becomes a link to the split's close page, with delete selected, so splits get the dirty check. |

Dragging a card to Done still only marks it done. There is no "Close" drop target, because a drop can't show findings.

### Outstanding-work chips

A check is costly: it runs git across several repos. So the board never runs it while drawing a page. Results are cached per packet with a timestamp and refreshed:
- when a packet is marked done;
- when its close page opens, or someone presses Re-check;
- when someone presses **Check all** (on `/packets` and in the Done column header), which runs as a task.

The cache does not refresh on a timer, so the board server stays quiet when nothing is happening.

Cached results show as small chips on cards and in a `/packets` column: **uncommitted**, **unpushed**, **no remote**, **busy**. The hover says "checked 3h ago". The `/packets` filter gains "outstanding work" and "ready to close".

### Closed packets

- **Where they are listed.** A **Closed** view, reached from a side-tab entry next to All packets. Each row shows:
  - name and board;
  - closed when, and by whom;
  - whether the folder was kept or deleted;
  - the check summary taken at close.

  The view has search and board filters, like `/packets`.
- **Row actions:**
  - **Reopen**, if the folder still exists.
  - **Delete folder…**, for closed packets whose folder was kept. It goes to the same close page.
  - **Forget** removes the closed record. Run history and token figures stay, but the packet no longer has its own page.
- **The closed packet's page** is the existing read-only archived view. Its banner reads: "Closed 2026-11-18 by matt · folder kept at … / deleted · [Reopen] [Delete folder…]". `ArchivedReadOnly` lets those two POSTs through, along with the board moves it already allows.
- **History, stats and runs pages** keep listing closed packets and mark them as closed.

### Permissions

The close and delete routes need the same owner check that `split` uses (`is_owner`). Someone who isn't the owner sees the findings but not the buttons. All POSTs carry the CSRF token, as the existing forms do.

### Routes

| Route | Purpose |
|---|---|
| `GET /p/{name}/close` | close page (`?delete=1` preselects delete) |
| `GET /p/{name}/check` | findings as JSON (`?refresh=1` runs the check again) |
| `POST /p/{name}/close` | `mode=close\|delete`, `stop`, `lifecycle`, `note`, `ack`, `fp` (fingerprint) |
| `POST /packets/bulk` | new `op=close` |
| `POST /checks/run` | Check all for a board, or for everything, as a task |
| `GET /closed` | closed view |
| `POST /closed/{id}/reopen`, `/closed/{id}/forget` | row actions |

## Things to add along the way

- **Ownership marker.** At creation, `make` writes `[origin] made = "new"` or `"adopted"` to `project.toml`, and dispatch writes it too. A small migration backfills `adopted` for every existing packet, which is the safe default. The user can run `wpk own <packet>` to claim one by hand.
- **One `closeout` module.** It holds `check`, `close` and `delete`. The CLI, the dashboard routes (`POST /p/{project}/close`, `GET /p/{project}/check`) and the split code all call into it, so there is one set of rules.
- **Board-wide check view** on the dashboard: an "outstanding work" filter that marks done-but-dirty packets. These are the ones most likely to be forgotten.

## Decisions (2026-11-19)

1. **"Remove from board" means leaving every active view.** The packet moves to the `closed/` store, stays in history and the Closed view, and can be reopened. "Off this board only" is the existing Move to board.
2. **No auto-close.**
   - The overview nudges with **Ready to close**, for done packets with a clean check, and **Close clean (N)** on the Done column does the closing.
   - No timer runs on the server.
   - Auto-close may come later, built on the same check.
3. **Commits on no remote are bundled automatically on delete.**
   - Before deleting, `close --delete` writes a `git bundle` per repo, holding only the commits that are on no remote, into history next to the harvested run.
   - The bundle cuts the commits row out of the acknowledgement checkbox: unpushed commits no longer need `--force`.
   - Uncommitted and untracked files, stashes, and plain folders still need it.
   - The closed packet's page shows **Restore commits…**, which runs `git clone`/`fetch` from the bundle into a folder you choose.
   - If bundling fails, the delete is refused.
4. **Open children block the parent.**
   - A child packet that is still open is a **busy** finding. The close page lists the children, each with a link to its own close page.
   - `--with-children` is a later follow-up.

## Built (2026-11-19)

**Code:**
- `src/work_packet/closeout.py`: `check`, `close`, `delete_folder`, `reopen`, `forget`, the closed store and the check cache.
- CLI in `cli.py`: `outstanding`, `close`, `closed`, and a new `rm`.
- Dashboard routes in `dash/app.py`.
- Templates: `close.html`, `closed.html`, `closed_one.html`, `_close.html`.

Tests are in `tests/test_closeout.py`.

**Changed from the plan:**
- **`wpk outstanding`, not `wpk check`.** `check` already validates the packet format.
- **`wpk closed [reopen|forget|delete] <id|name>`, not `wpk reopen-closed`.** `wpk closed` on its own lists them.
- **No backfill migration.** A packet with no `[origin] made` counts as adopted, which is what the backfill would have written. `wpk own` is not built.
- **Bundles are thin when the repo has a remote.** Restoring one means cloning the remote, then `git fetch <bundle>`. The record keeps the remote's URL, and the closed page prints the commands.
- **Commits stay in the main repo for worktrees.** For a worktree of a repo outside the folder (splits, legacy `work/`), the commits live on in that repo. They show as a note, not as unsaved, and are not bundled.
- **`split.remove` now goes through `closeout.close(delete=True)`.** That gives it the dirty check and a history harvest. It still keeps the journal under `splits/removed/` and deletes a branch that was brought in. The project page's split row adds **Check it first…**, a link to the close page.
- **Fix buttons on the close page are links**: Watch it, Answer, See who, Jobs, Close <child>, Shell. Queued work, stranded VS Code servers and board shells are ended by **Stop everything and close**.
- **The overview item for packets with unsaved work is NOT SAVED**, not "Done, not pushed". It lists the chips: uncommitted, unpushed, not in git.
- **`back()` in `dash/app.py`** now appends its flash message with `&` when the URL already has a query.

**Left out on purpose:**
- **Push…** on the close page. It is outward-facing, so the user pushes themselves, from **Shell**.

**Added after v1 (also 2026-11-19):**
- **Closed packets stay readable.** `archived.get_or_closed` lets the dashboard open a closed packet's project and packet pages read-only, from the kept folder or from the history store, with a "Closed" banner that links to `/closed/<id>`. POSTs to them return 409.
- **Stats keep a closed packet's cost.** The stats page and the overview's spend count closed packets (`archived.closed_entries`) and mark them *closed*.
- **Folders are deleted in the background.** On the dashboard, Close and delete (and Delete folder) close at once, then remove the folder in a background thread. The record says `deleting` until it is done, and the closed page refreshes and shows *deleting…*. The CLI still deletes in place.
- **`--with-children`** (CLI), and on the close page a checkbox, shown when open children are the only busy finding. Each child is closed first under the same rules, and a child that refuses stops the close.
- **The packet's own files are not "not in git".** For a folder that is not in git, the card, `.work-packet/` and a `.claude/` holding only wpk's `settings.local.json` don't count. A fresh folder with nothing of yours in it deletes without `--force`.

**Not built:**
- **The DFM runs page (`/runs`) is not marked.** It lists DFM runs, not packets, so there is nothing to mark there.

## Steps

Each step ships its CLI and dashboard halves together.

- [x] 1. **Check.**
  - `closeout.check`, covering busy findings and multi-repo git findings, with tests for git and plain folders.
  - `wpk outstanding` (text, `--json`, `--board`/`--all`).
  - `GET /p/{name}/check`; a read-only close page that shows findings with Re-check.
- [x] 2. **Check cache and chips.**
  - Results cached per packet, refreshed when a packet is marked done, on Re-check, and on Check all (`POST /checks/run`, as a task).
  - Chips on cards and `/packets`; "outstanding work" filter.
- [x] 3. **Ownership marker** in `make` and dispatch, plus the backfill migration; shown in the close page header.
- [x] 4. **Closed store.**
  - `closed/` registry records; archived, history and runs views read them.
  - `/closed` view, with Reopen and Forget; the closed packet page banner.
  - `wpk reopen-closed`.
- [x] 5. **Close.**
  - `wpk close` (harvest, move the record, `--stop`, `--drop`) and the new `rm` semantics.
  - Close / Stop-everything-and-close buttons, with the fingerprint guard and fix buttons.
  - Close… on the packet page and card menu.
- [x] 6. **Bulk and sweep.**
  - Bulk `op=close`; Done column **Close clean (N)**.
  - Overview **Ready to close** / **Done, not pushed** items.
- [x] 7. **Delete.**
  - `close --delete` with the ownership gate and the automatic bundle of commits on no remote, running as a dashboard task.
  - **Restore commits…** on the closed packet's page.
  - Close-and-delete with acknowledgement; Delete folder… from `/closed`.
  - `split.remove` moved onto this path, and the project page's split link pointed at the close page.
- [x] 8. **Docs:** update `boards.md`, `run-history.md` and `run-binding-v1.md` R8 to point here.
