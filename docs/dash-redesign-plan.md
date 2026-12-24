# Dash redesign: implementation plan and status

Implements `docs/dash-ux-review.md` (§4 architecture, §5 order of work).
Started 2026-12-06.

## Decisions on the review's open questions (§6)

Taken as defaults so work can go ahead; each is easy to change.

1. **STALE** goes to a weekly Tidy pass: a Tidy page with a sidebar badge, and
   a "Tidy: N" link on Home. No Home rows.
2. **Your turn** stays in *Act* whatever its age. A *quiet* session (said it
   was working, then went silent) goes to *Tidy*.
3. **REVIEW and DONE** share the *Review* column and keep their own labels and
   actions (in the `⋯` menu).
4. **Activity** shows 7 days on the page; filters reach older events.
5. **Inbox size** is out of scope here: the board just stops rendering it.

## How rows are classed

| Region | Kinds |
|---|---|
| Act | needs (asks), failed, blocked, trouble, stalled (request), stuck, yourturn, atrisk, job that failed |
| Review | done, stopped, job that succeeded |
| Tidy | rot (stale), closeable (ready to close / not saved), stale (quiet session) |
| Watch | running, yours, queued, sleepers, live harness sessions |

## Steps

| # | Change | Status |
|---|---|---|
| 1 | Home: split attention into Act / Review; Tidy page for rot/closeable/quiet; counts equal lists | done |
| 2 | One primary button + `⋯` overflow per row | done |
| 3 | Watch column (running, yours, coming up, live sessions) at the top | done |
| 7 | Status strip on Home; Boards table → one-line roll-up (table moves to Statistics) | done (strip on Home only, not yet every page) |
| 4 | Board page: Inbox column → chip linking to the triage page | done (empty-column strips and Done-7-days not done) |
| 5 | Project/packet pages: sticky Now/Next header, collapsed report/sessions/files | done (root packet page not yet redirected to the project) |
| 6 | Activity page, 24h strip on Home, Activity tab per project | done |
| 8 | Jump box (Ctrl-K, `/`) and list keys | done (j / k / Enter; a, s, x, e not done) |

Check after each: `docs/dash-ux-review/shots.sh` (page heights, button count).
Target: Home ≤ 1 screen at 1600×1000, ≤ 40 buttons.

## Status

- 2026-12-06: plan written; starting steps 1–3 and 7 (Home).
- 2026-12-06: steps 1–3, 7 done. Rows: `templates/_attn.html` (pill, one line,
  primary action, ⋯ menu); `data.region/regions/watch/rollup`; `/tidy`
  (`tidy.html`); Boards and Recent VS Code sessions tables moved to `/stats`;
  sidebar: Overview → Home, + Tidy, placeholders (Inbox/Outbox/Connections)
  hidden. Live data: Home 3,666 px → ~1,100 px. Tests updated (test_dash,
  test_collab_g, test_collab_c4, test_closeout, test_boards, test_waiting).
- 2026-12-06: step 4 done: the Inbox column shows "N to-dos → triage"
  (`/backlog#inbox`); requests from others still show. `/b/main` 5,902 → 1,190 px.
- 2026-12-06: step 5 done. Sticky `.phead` (name, state, Now / Next) on the
  project tabs (`_tabs.html`) and the packet page; the report shows its lead and
  Open items, the rest under "The full report" (`_report.html` `fold=`);
  sessions: open ones shown, ended under "Show N ended" (`_vscode.html`
  `folded`); packet page: Status as a compact panel under the report, state
  files folded when more than 5, Steps shows the newest 25 (older folded), the
  draft checkpoint is a banner and the form stays shut. A project page that
  marks the project seen now renders its seen state. pssc-debug: project
  3,237 → 2,505 px, packet 11,900 → 5,963 px (Tokens tables are the rest).
- Also fixed (separately): a race in `sched/dispatcher.py` where an ended IDE
  job's record went before `stopped.json` was written (the flaky
  `test_a_stopped_ide_starts_again_only_when_you_ask`).
- 2026-12-06: step 6 done. `/activity` (`activity.html`, row macro in
  `_activity.html`): every root packet's timeline merged newest first, grouped
  by day, filters board / project / kinds / 1-7-30 days (in the URL), a "since
  you last looked" divider. Home's "Since you were last here" became a
  fixed-height "Recent activity" strip (last 24 h); each project's tab strip
  links to its Activity. `data.since_last` removed (unused).
- 2026-12-06: step 8 done. `jump.js` (every page; a "jump… /" button in the
  header): Ctrl-K or `/` opens a search over `/jump.json` (projects, boards,
  pages); on Home, Tidy and Activity `j` / `k` move between rows and Enter or
  `o` opens the row's primary action. Checked in headless Chrome with a key
  harness.

## Not done (candidates for later)

- Status strip on every page (it is on Home only).
- Board: empty columns as narrow strips; Done limited to 7 days.
- Root packet page redirecting to the project page's Summary.
- Single-key row actions beyond open (answer, snooze, tick, mark seen).
- A Tidy count in the sidebar (Home's roll-up line has it).

## Test status (2026-12-06)

Full suite: 1,779 passed, 4 failed. Three were from this work and are fixed:
Home's Today line lost the brief's "not today" / "to decide", and a ledger test
read the old Spend tile. The fourth,
`test_ledger.py::test_a_reply_is_counted_once_across_revisions_resumes_and_passes`
(3 replies, expected 2), also fails on a clean checkout of HEAD, so it was
already broken; it is not touched here.
