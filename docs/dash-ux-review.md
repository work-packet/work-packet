# wpk dash: UX review and a proposed information architecture (draft, 2026-12-05)

Status: built 2026-12-06; see docs/dash-redesign-plan.md for what was done and what is left.

Screenshots of the live dash (127.0.0.1:7878, 1600×1000 viewport, taken
2026-12-05 ~22:45) are in `docs/dash-ux-review/`. They are not committed.

## 1. The complaint, made measurable

> "I often need to scroll and search to find the activity and status data I'm looking for."

What the live dash shows today:

| Page | Height | Screens at 1000px | What is above the fold |
|---|---|---|---|
| Overview `/` | 3,666 px | ~3.7 | tiles, board chips, 10 of 36 attention rows |
| Board `/b/main` | 5,902 px | ~6 | Inbox column (484 to-dos), 1 *Needs you* card |
| Project `/p/pssc-debug` | 3,237 px | ~3.2 | header, task timeline |
| Packet `/p/pssc-debug/62929736…` | 5,893 px | ~6 | header, start of the final report |

The Overview has **125 buttons**. Its attention list has **36 rows of 8 kinds**:
15 STALE, 10 REVIEW, 3 ASKS, 3 DONE, 2 NOT SAVED, 1 REQUEST, 1 JOB, 1 YOUR TURN.

The questions the Overview is meant to answer (docs/overview.md, "Problem")
are still the right ones. The trouble is how the answers are laid out:

1. *Does anything need me right now?* Partly answered. The 4 rows that block
   work (3 ASKS, 1 REQUEST) are at the top, but they look the same as the 32
   that don't.
2. *What is running, and is anything stuck?* Answered at y≈3,000 px
   ("In progress", "Coming up"), below the attention list and the Boards table.
3. *How is each board doing?* Answered by a 12-column table in which 5 columns
   are all zero.
4. *What am I spending?* Answered well, in the tiles.
5. *What happens next?* "Coming up" is at the bottom of the page.

What is missing is a sixth question, the one the complaint is about: **what
happened recently?** No page shows activity in time order across packets,
sessions, jobs and runs. To answer it today you have to look in four places:
the attention row "ago" text, the Boards "Last step" column, the Recent VS
Code sessions table, and each packet's log.

## 2. Findings

### F1. One list for everything; everything has the same weight (Overview)

`Needs you` mixes work that blocks progress (ASKS, REQUEST, YOUR TURN), results
waiting to be read (REVIEW, DONE, JOB), and cleanup (STALE, NOT SAVED). Each
row has the same height, font and pill style. The orange/amber pill is used
for ASKS, REQUEST, YOUR TURN, STALE and NOT SAVED, so the colour that should
stand out is on 22 of 36 rows.

- The 15 STALE rows ("untouched for 24 days (next allows 21)") take more room
  than everything that blocks work.
- The tile says **Needs you 14**, but the list under it has 36 rows. (14 is the
  project count from the sidebar badges.) When a count doesn't match the list
  under it, users stop trusting the count and scroll to check instead.

### F2. Live status is at the bottom

"In progress" (3 rows: two studio sessions and fw-wb-dma) and "Coming up" are
below the attention list and the Boards table. The **In progress 3** tile
doesn't link to them. Whether the runner is doing anything right now is split
between the *Pool: running* tile, the In progress section and the Sessions
table's "running/busy" column.

### F3. Too many buttons per row

A REVIEW row has 7 controls: Open, Done, Close…, Next…, Open ▾, ×, Snooze. A
STALE row has 4. Across 36 rows that is a column of about 200 equal-weight
buttons, which pushes the summary text (the part you read) into a narrow
column and cuts it short with "…". There is no tooltip with the full text.

### F4. Tables with columns that are mostly empty (Overview: Boards, Sessions)

- **Boards**: Inbox, Working: you, Working: agent and Waiting are 0 on all 13
  rows. Cost, Context and Per day are blank on 8 rows. The useful signals
  (needs-you count, last step, spend sparkline) are spread across 1,400 px.
- **Recent VS Code sessions**: 8 rows. Several have "waiting for you" from 1 day
  ago, which repeats (and ages differently from) the attention list's YOUR TURN.
  Three rows say "packet not determined".
- Two settings switches (*Status drafts*, *Claude Code hooks*) sit under the
  sessions table. Settings don't belong on a status page.

### F5. The inbox takes over the board page

`/b/main` is a kanban. The Inbox column holds 484 to-dos, each with
Make packet / Merge ▾ / Tomorrow / Until… / Drop. It makes the page 6 screens
tall, while the columns that hold packets (Needs you 1, Parked 5, Done 6)
take up one screen. In the sidebar, *Inbox* is greyed out as if it were
empty. 484 untriaged items is a backlog. A status view shouldn't render it in
full.

### F6. Project and packet pages repeat each other and bury the status

- The project page and its root packet page both show the whole final report
  (about 900 px) and the same 14-row sessions table.
- On the packet page, the **Status** key/value block (state, step, owner,
  autonomy, updated) is at y≈2,400 px, under the report, sessions table,
  draft-checkpoint form and outline. After it comes a list of about 150 state
  files.
- The most useful line on the packet page is the "Now: nobody is on it · next
  move: **yours** (finished; mark it done or hand it more)" line in the header.
  It is set in small grey text.
- 11 of the 14 sessions on pssc-debug are ended or idle. Showing them all by
  default hides which one, if any, is live.

### F7. Navigation duplicates itself, and the "you are here" cues are weak

- Board filters appear twice on the Overview: the sidebar BOARDS list and a
  row of board chips under the tiles.
- Several entry points look disabled: the top-bar `live` and `console` chips,
  and the greyed *Inbox*, *Outbox* and *Connections* in the sidebar.
- There is no global search or jump-to. *All packets* has a search box, but
  only on that page.

### F8. Time is shown three ways

"1h 5m ago", "2026-11-07 17:48" and "2026-12-05T21:36:47Z" all appear,
sometimes on the same page. Relative times on lists, with the absolute time on
hover, would be consistent.

### What works and should stay

- The spend and quota tiles: dense, glanceable, with clear sub-lines.
- Sidebar board badges (needs-you count per board).
- The project timeline (task × time Gantt with red failure ticks). It shows
  what happened at a glance.
- The packet header's Now / next-move sentence: the right idea, under-styled.
- *All packets*: a real filterable table with bulk actions.

## 3. Principles for the redesign

1. **Organise by what the user is trying to do, not by data source.** Four
   modes: *Act* (it's blocked on me), *Watch* (it's running), *Review* (it
   finished; I haven't read it), *Tidy* (housekeeping). Each mode gets its own
   region, colour and kind of action.
2. **The home page fits in one screen.** Each region has a fixed height and
   scrolls inside itself, with "N more →" links. The page doesn't grow with
   the data.
3. **Counts equal lists.** Every number links to exactly the list it counts.
4. **Colour means one thing.** Red: failed or blocked. Amber: waiting on you.
   Blue: running. Green: finished and unread. Grey: stale or idle. Nothing
   else is coloured.
5. **One primary action per row, the rest in an overflow menu.** The primary
   action depends on the kind of row: Answer / Review / Open.
6. **Recent activity is a page of its own:** a time-ordered feed you can
   filter, not something you piece together from columns.
7. **Show the current item first, history on request.** Live sessions by
   default, ended ones behind "show 11 ended". The latest report collapsed to
   its headline and the first paragraph.
8. **Get anywhere from the keyboard.** A jump box (Ctrl-K / `/`) on every page;
   `j`/`k` and single-key actions on lists.

## 4. Proposed architecture

### 4.1 Site map

```
Home  (one screen: Act | Watch | Review, plus a status strip)
Activity  (new: time-ordered event feed, filterable)
Packets  (today's All packets, with saved views: Running, Needs you, Failed, Stale, Closed)
Boards ▸ <board>  (kanban of packets; the inbox is a count chip, not a column)
Inbox  (triage page for the 484 to-dos; out of status views)
Tidy  (stale, not saved, unreadable projects, unbound sessions; a badge count)
Insights  (Statistics, spend, token use, DFM runs)
System  (Scheduler, Settings, Console, Connections)
```

The sidebar shrinks to these 8 entries plus the board list. Brief and Backlog
go under Packets (as views) or Insights. Closed becomes a Packets view.

### 4.2 Home wireframe (1600×1000)

```
┌ wpk ─ [⌘K  jump to packet, project, board…] ───────── pool ● running · cores 0/4 · today $113 · quota 49% (2d19h) ┐
├─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ ACT · 5                       │ WATCH · 3 live, 0 queued          │ REVIEW · 13 unread                             │
│ ─────────────────────────     │ ───────────────────────────────── │ ─────────────────────────────────────────────  │
│ ● ASKS  dv-solve-synth-feat.  │ ▶ dv-flow-simbench-2   studio  12m│ ✓ pssc-debug     Phase A: C engine host ABI…  │
│   Push the finished branch…   │ ▶ dv-solve-research    studio  40m│   1h ago · $67  [Review]                       │
│   main · 6d    [Answer]  ⋯    │ ▶ fw-wb-dma            yours      │ ✓ pssc-requests-py  pssc 0.5.0 …   18h [Review]│
│ ● ASKS  fw-hdl-xls  3 qs      │ ───────── next up ─────────────── │ ✓ fw-hdl-sync   eth-plan.md written… 20h       │
│ ● ASKS  pssc-gen-enh  2 qs    │ nothing queued or asleep          │ ✓ psslift-setup CI test fails … 1d             │
│ ● REQ   fw-des → dv-solve-…   │ ───────── sessions ────────────── │ … 9 more →                                     │
│ ● TURN  pssc-debug (Claude)   │ 8bd8138b pssc-debug  running 2h   │                                                │
│ ✗ FAILED  (none)              │                                   │                                                │
├───────────────────────────────┴───────────────────────────────────┴────────────────────────────────────────────────┤
│ RECENT ACTIVITY (last 24h)                                               all boards ▾   kinds ▾   [Open feed →]    │
│ 22:40  pssc-debug      step 920 finished · Phase A closed                                                           │
│ 20:13  pssc-debug      Claude (terminal) turn finished, waiting for you                                             │
│ 15:02  fw-hdl-sync     task 4 report: eth-plan.md written                                                           │
│ …                                                                                                                   │
├─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ BOARDS  main ●1 · edapack ●3 · featherweight-hdl ●4 · fvutils ●2 · psstools ●4 · 8 quiet      Tidy: 15 stale · 2 unsaved · 484 inbox →
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

Notes:

- **Status strip.** The pool, cores, spend and quota tiles shrink to one line
  in the header, on every page. Each part turns red or amber only when it
  needs action, as today. Big tiles are kept only for counts you act on, and
  those are the column headers above (Act 5, Watch 3, Review 13).
- **Act** holds only blocking items (asks, requests, your-turn, failures),
  oldest first, with one primary button: Answer, Reply or Open. Snooze, Done
  and the rest go in the `⋯` menu.
- **Watch** puts running steps, studio sessions, jobs, what's next and live
  harness sessions in one place, each with elapsed time. Ended or idle
  sessions are not shown here.
- **Review** holds finished-and-unread items (today's REVIEW, DONE and JOB).
  The Review button opens the report in a side panel (see 4.5), so you can
  read and mark seen without leaving Home.
- **Recent activity**: the last 24 h of the Activity feed (4.3), limited to a
  fixed height.
- **Boards** become a one-line roll-up. Quiet boards fold into "8 quiet". The
  full table moves to Insights, with the all-zero columns removed or hidden
  when empty.
- **Tidy** is a link with counts. STALE and NOT SAVED rows leave the home page.

### 4.3 Activity (new page)

This is the page for "what happened?". It is one stream, newest first, merged
from data the board already reads:

| Source | Events |
|---|---|
| packet steps | step started/finished/failed, task completed, report written |
| attention | ask raised/answered, request sent, checkpoint recorded |
| harness sessions (hooks) | turn finished, waiting for you, permission asked |
| jobs / `wpk run` | job started/finished, exit code |
| scheduler | packet queued, woke, slept, pool mode changed |
| DFM runs | run finished/failed |

- Filters: board, project, kind, "only things that need me". Filters live in
  the URL, so a filtered view can be bookmarked.
- Rows are grouped by day, and a "since you last looked" divider uses the
  `seen` state that already exists.
- The same component, filtered to one project or packet, replaces the long
  per-packet sections. It becomes the *Activity* tab on project and packet
  pages.

### 4.4 Board page

- The kanban shows packet columns only (Needs you, Working, Waiting, Parked,
  Done). The Inbox becomes a header chip ("Inbox 484 → triage") that links to
  the Inbox page filtered to this board.
- Empty columns shrink to a narrow labelled strip.
- Done shows the last 7 days, with "N older".

### 4.5 Project and packet pages: one canonical page, a sticky header

```
┌ psstools / pssc-debug                                   [primary: Mark done]  [Hand off…]  ⋯ ┐
│ ● COMPLETED · Now: nobody on it · Next: yours (mark done or hand more) · 920 steps · $1,091  │  ← sticky
├ Summary | Activity | Timeline | Tasks (11) | Sessions (1 live / 14) | Files | Settings ──────┤
```

- The **Now / Next** sentence becomes the header line, full-size, and stays
  visible while you scroll.
- **Summary**: the latest report's headline, first paragraph, and Open items
  (the part that asks for action). Decisions and Deliverables fold away.
- The report is shown in one place only: the project page shows the root
  packet's report. The packet page shows a child packet's own report, and for
  a root packet it redirects to the project page's Summary.
- **Sessions**: live sessions shown, ended ones behind a "Show 11 ended" link.
- **Files**: state files as a folder tree, collapsed by default, with search.
- **Status** key/values move into a compact two-column panel next to Summary,
  where it can be seen without scrolling, rather than at y≈2,400.
- The draft checkpoint becomes a banner ("A draft checkpoint is ready ·
  Review · Accept"), not an open form in the middle of the page.

### 4.6 Lists, everywhere

- Each row has one primary action and an overflow `⋯` menu. Bulk actions
  appear only when rows are ticked, as in *All packets*.
- Full summary text on hover, or the row expands on click. No unexplained
  "…".
- Keys: `j`/`k` move, `Enter` opens, `a` answers, `s` snoozes, `x` ticks,
  `e` marks seen.
- Relative time, with the absolute time in a `title` tooltip.

### 4.7 Global

- A **jump box** (Ctrl-K or `/`) on every page that searches packets,
  projects, boards and commands ("snooze all stale", "new packet").
- **Settings switches** (status drafts, Claude Code hooks) move to Settings.
- Links that work look like links. Remove or label the ambiguous `live` and
  `console` chips, and hide sidebar entries that are greyed out (Outbox,
  Connections) until they have content.

## 5. Suggested order of work

Each step can ship on its own and is ordered by how much less scrolling it
buys for the effort.

| # | Change | Effort | Effect |
|---|---|---|---|
| 1 | Split the attention list into Act / Review / Tidy; move STALE and NOT SAVED to a Tidy page; counts match lists | S | Overview drops ~17 rows; blockers stand out |
| 2 | One primary button plus a `⋯` menu per row | S | ~125 → ~40 buttons on Home; summaries get room |
| 3 | Move In progress / Coming up / live sessions into a Watch column at the top | S | Live status above the fold |
| 4 | Inbox column → chip on boards | S | `/b/main` from 6 screens to ~1 |
| 5 | Sticky Now/Next header; collapse report, sessions and files on project/packet pages | M | Status visible without scrolling |
| 6 | Activity feed page, plus a 24h strip on Home and an Activity tab per project | M | Answers "what happened" in one place |
| 7 | Status strip replaces the system tiles; Boards table → roll-up line + Insights | S | Home fits in one screen |
| 8 | Jump box and keyboard shortcuts | M | Search without going to All packets |

How to check: repeat the measurements in §1 after each step (`docs/dash-ux-review/shots.sh`
re-takes the screenshots and prints page heights and the button count). Target: Home ≤ 1
screen at 1600×1000, ≤ 40 buttons, and every actionable count clickable to a
list of exactly that length.

## 6. Open questions

1. Is STALE something you want to act on daily, or is a weekly Tidy pass
   enough? The answer decides whether it gets a Home badge or only a sidebar
   badge.
2. Should a session "waiting for you" that is more than N hours old count as
   *Act*, or decay into *Review*? Today it appears in both the attention list
   and the sessions table.
3. Should REVIEW and DONE merge into one "Finished, unread" state? They differ
   in their actions (Next… / Close…), not in what you do first, which is read
   the report.
4. Activity feed retention: is 7 days enough on the page, with older events
   reachable through filters?
5. The inbox has 484 items. Is that a triage problem to solve (auto-expire
   runner suggestions older than N days?), or a store you expect to keep?
