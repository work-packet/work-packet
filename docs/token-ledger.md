# Token ledger: every session's tokens in one place (design, 2026-11-07)

Goal: count the tokens of **every** Claude session that works on a packet,
the runner's steps and the sessions people drive (VS Code web or desktop,
plain terminals), in one ledger. Use it for two things:

- **relative activity:** which packets, boards and people are busy, and when;
- **relative cost:** where the money (or the subscription quota) goes, runner
  vs. interactive.

This is the data behind docs/collaboration.md §7.5 ("All the cost, honestly
split") and the card's "$1.90 sessions" (§8.3). It extends
docs/token-dashboard.md, which covers runner steps only.

## 1. Where we are

| Source | What is recorded | Where | Gaps |
|---|---|---|---|
| Runner steps | full token detail per step, cost, quota readings | step `meta.json` (token-dashboard.md) | none for steps; but read per step, so a cross-packet "today" means walking every step |
| Web VS Code sessions | a running total per session (`usage`), deduped by message id | `$WPK_HOME/ide/sessions/<harness>-<sid>.json` (`ide_sessions.Collector`) | lifetime total only, no time buckets; pruned at 30 days / 500 records; packet often unresolved |
| Desktop VS Code, terminals | same record, via the session hooks' presence (`ide_sessions.hook_pass`) | same | only sessions whose hooks are installed and whose presence record names a transcript |
| Sessions wpk never sees | nothing | — | everything |

What the dashboard shows today (found 2026-11-07, when "Spend today" read
$0 after a busy day of interactive work):

- "Spend today" sums runner steps only (`dash/data.py`, `tiles.spend_today`).
- `data.session_spend` adds interactive sessions, but:
  - it counts a session's **lifetime** total if the session was active at all
    today (326M tokens on 2026-11-07, mostly cache reads);
  - the `claude` profiles have no `price`, so it can't give dollars.
- Nothing totals sessions per packet. 5 of that day's 6 session records had
  no packet.

## 2. The approach

The transcripts already hold everything needed. Each assistant line in
`~/.claude/projects/<dir>/<session>.jsonl` carries:

- `timestamp`, `sessionId`, `cwd`, `gitBranch`, `entrypoint`, `isSidechain`;
- `requestId`, and `message.id`, `message.model`, `message.usage` (input,
  output, cache write split by TTL, cache read).

So tokens can be counted **per reply, at the time they were spent**, rather
than as a session total. Then "today", "this hour" and "last week" are exact,
and nothing has to be snapshotted at midnight.

One collector reads every transcript incrementally and writes hourly buckets
to a ledger. Each bucket is attributed to a packet where one can be found,
and marked runner or interactive. Every view reads the ledger.

```
 ~/.claude/projects/**/*.jsonl ──► collector ──► $WPK_HOME/usage/ledger.db ──► dashboard, wpk stats
 (all sessions, incl. runner)      (cursor per file,   (hourly buckets,
                                    dedupe, attribute)  durable)
```

### 2.1 Why one path for runner and interactive

The runner's steps are Claude sessions too, and their transcripts land in the
same folders. Reading both through one collector means one counting rule, one
dedupe and one time base, so runner and interactive numbers are comparable.
The runner passes `--session-id` (`harness/claude.py`), so wpk knows each
step's session id **before** it starts and can label it runner (§4).

Step `meta.json` stays as it is: it is the per-step record that the step and
packet views, budgets and quota estimates use. The ledger is for views across
packets and over time. A check (§7) keeps the two in agreement.

### 2.2 Why the ledger must be durable

Claude Code deletes transcripts after 30 days by default (`cleanupPeriodDays`).
So the ledger cannot be a cache rebuilt from transcripts. It is the record.
It is rebuildable only for the window the transcripts still cover.

### 2.3 The ledger outlives packets (decided 2026-11-13)

Packets go away: they are archived, deleted, moved, or live on a desk that is
gone. Their cost must not go with them. So:

- **Every cost view reads the ledger only.** Overview "Spend today", the
  Statistics page, the board rows and a project's Cost tab do not walk step
  `meta.json` or `usage/sessions/*.json` to add up money. (Today they all do,
  through `stats.collect` and `tokens.session_buckets`.)
- **The runner's cost goes in the ledger too.** When a step settles, the runner
  writes a `step` row (§3) with its tokens and Claude Code's own
  `total_cost_usd`. Transcript rows for the step's session still count the
  tokens. The step row carries the harness-reported dollars, which are the
  runner's real figure (basis `harness`).
- **Rows carry their labels.** Attribution stores the board, project and packet
  name and title as they were, so a row whose packet is gone still shows under a
  readable name ("removed" marked in the views), never as a bare wpid.
- **The ledger is wpkd's, kept locally** in `$WPK_HOME/usage/ledger.db`, never
  inside a packet. Backups and `wpk home` moves carry it.
- Packet-level views (one step, one packet's budget) may still read
  `meta.json`. That is per-step detail, not the record of spend.

As built (§8.2): live packets' steps are still read from `meta.json`, and
the ledger supplies sessions and the steps of packets that are gone.

## 3. The ledger

SQLite at `$WPK_HOME/usage/ledger.db`, as `history.db` is (`history.py`).

```sql
-- One row per (hour, session, model): the unit every view sums.
CREATE TABLE usage (
  hour        INTEGER NOT NULL,   -- epoch seconds, floored to the hour (UTC)
  harness     TEXT    NOT NULL,   -- claude | codex
  session     TEXT    NOT NULL,   -- the harness's session id
  model       TEXT    NOT NULL,
  source      TEXT    NOT NULL,   -- runner | interactive | studio | console | model-call
  client      TEXT,               -- vscode-web | vscode-desktop | terminal | sdk | NULL
  host        TEXT    NOT NULL,   -- where the transcript was read
  user        TEXT,               -- whose session (the OS user, or the board login)
  project     TEXT,               -- NULL: unattributed
  wpid        TEXT,
  step        INTEGER,            -- runner rows: the step number
  replies     INTEGER NOT NULL DEFAULT 0,
  input       INTEGER NOT NULL DEFAULT 0,
  output      INTEGER NOT NULL DEFAULT 0,
  cache_w5m   INTEGER NOT NULL DEFAULT 0,
  cache_w1h   INTEGER NOT NULL DEFAULT 0,
  cache_read  INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (hour, harness, session, model, host)
);
CREATE INDEX usage_packet ON usage(project, wpid, hour);

-- Replies already counted: the dedupe (§5.1). Kept 45 days.
CREATE TABLE seen (
  harness TEXT, msg TEXT, hour INTEGER, session TEXT,
  input INTEGER, output INTEGER, cache_w5m INTEGER, cache_w1h INTEGER, cache_read INTEGER,
  PRIMARY KEY (harness, msg)
);

-- Read position per transcript file.
CREATE TABLE cursor (path TEXT PRIMARY KEY, inode INTEGER, size INTEGER, offset INTEGER,
                     session TEXT, t REAL);

-- How a session was attributed, and the evidence (§4). The names are copied
-- in when attributed, so the row reads the same after the packet is gone (§2.3).
CREATE TABLE session (harness TEXT, session TEXT, source TEXT, client TEXT,
                      board TEXT, project TEXT, wpid TEXT, packet_name TEXT,
                      step INTEGER, how TEXT, cwd TEXT,
                      first_t REAL, last_t REAL, PRIMARY KEY (harness, session));

-- One row per settled runner step: the harness's own cost and the step's
-- tokens, written by the runner when the step settles (§2.3).
CREATE TABLE step (wpid TEXT, step INTEGER, attempt INTEGER, session TEXT,
                   board TEXT, project TEXT, packet_name TEXT, profile TEXT, model TEXT,
                   start REAL, end REAL, outcome TEXT, cost_usd REAL, cost_basis TEXT,
                   input INTEGER, output INTEGER, cache_w5m INTEGER, cache_w1h INTEGER,
                   cache_read INTEGER, quota_5h REAL, quota_week REAL,
                   PRIMARY KEY (wpid, step, attempt));
```

Notes:

- **Hourly buckets** keep the table small: a busy session is ~10 rows a day.
  A reply's tokens go in the hour of its `timestamp`.
- **Attribution lives on the session row**, and `usage.project/wpid` copy it.
  When a session is attributed later (a launch record or a checkpoint turns
  up), its usage rows are updated in one statement. Nothing is re-read.
- **Tokens, not dollars, are stored.** Cost is computed when a view is drawn,
  from the profile `price` table (`cost.priced`), so a price change re-prices
  history and the numbers are always labelled an estimate.
- **Subscription quota** isn't per reply, so it stays on steps
  (token-dashboard.md). The ledger's share of tokens can be shown beside it.

## 4. Attribution: which packet, which source

For each new session the collector tries these in order and records which
rule matched (`session.how`):

| # | Rule | Gives | Notes |
|---|---|---|---|
| 1 | session id is a runner step's (`--session-id`, recorded at launch) | runner, project, wpid, step | the runner writes the id to the step dir *before* starting Claude, so the sweep never mislabels a step |
| 2 | session id is the board console's or the studio's | console / studio | they also pass their ids |
| 2a | session id is a wpk model call's (`scribe.call_model`: status keeper, focus brief, studio drafts) | model-call, project, wpid when the call is about one packet | `call_model` passes `--session-id` and records it with what the call was for; without this the calls look like interactive work in wpkd's cwd (L0) |
| 3 | a launch collector or the session hooks already bound it (`ide_sessions` records, `attribution` confirmed / hook) | interactive, client, project, wpid | reuses today's binding |
| 4 | env of a live `claude` process: `WPK_WPID` | interactive, project, wpid | set in terminals wpk opens |
| 5 | `cwd` is inside a packet's workspace or a packet worktree (`setup.target`, `target_folders`) | interactive, project, wpid | the longest matching root wins; covers sessions started outside wpk |
| 6 | `cwd` is inside a project's checkout but no packet's | interactive, project | packet NULL |
| — | none | interactive, unattributed | shown as "elsewhere", never dropped |

Sub-agent transcripts (`isSidechain`, and the `subagents/` files under a
session) take their parent session's attribution and source.

Rule 5 needs every registered project's roots, which `registry.entries`
already gives. The 5-of-6 failure on 2026-11-07 should be explained before
step L3 (§8): either the launches had no packet, or `ide_launch.packet_of`
missed it.

## 5. The collector

`usage/collect.py`, run by `wpk serve` every 30 s (and by `wpk usage collect`
for a one-off):

1. **List** transcript files changed since the last pass: walk
   `<claude_dir>/projects/*/` (and `CLAUDE_CONFIG_DIR`, codex's `sessions/`),
   comparing size and mtime with `cursor`. A full walk of 167 folders is a
   stat per file. No transcript is opened unless it grew.
2. **Read new bytes** from the cursor offset, whole lines only (reuse
   `ide_sessions.read_new`). A file that shrank or changed inode is re-read
   from 0, and the dedupe absorbs the repeat.
3. **For each assistant line with usage:** dedupe (§5.1), bucket by hour, add.
4. **Attribute** any new session (§4).
5. **Commit** the pass in one transaction with the cursors, so a crash
   repeats a pass rather than half-applying it.

The first pass on an existing machine backfills what the transcripts hold
(≈30 days; 1.9 GB on the author's machine). It runs in the background, reads
in chunks, and shows "backfilling: N of M files" on the Statistics page.

### 5.1 Dedupe

- A reply can appear more than once: as streamed revisions with the same
  `message.id` (the last has the final usage), and copied into a new file when
  a session is resumed or forked.
- Key: `(harness, message.id)`, falling back to `requestId`.
- A repeat **replaces** the earlier usage: subtract the old figures from their
  bucket, add the new ones. This is what `ide_sessions._claude_note_usage`
  does, but for every file at once (the `seen` table) rather than a window of
  recent ids in one file.
- `seen` rows older than 45 days are dropped; a reply that old is not resumed.

### 5.2 Other machines

Transcripts live where `claude` runs. A web VS Code on another host (a sched
node, a desktop) has its own `~/.claude`.

- **Shared home** (the NFS case in docs/distributed.md): one collector sees
  everything. The `host` column comes from the transcript's path, or the
  launch record.
- **Separate homes:** each host runs the collector (`wpk usage collect
  --push`) and sends its new rows to the board's wpkd over the existing
  authenticated channel. The ledger's primary key includes `host`, so merging
  is an upsert. This fits docs/multi-machine-plan.md and waits on it.

### 5.3 What replaces what

- `ide_sessions` keeps its job: live state for the board (turn state, who's
  blocked, presence). Its `usage` field stays for the session tables, but
  spend figures stop reading it.
- `data.session_spend` is replaced by a ledger query.
- `stats.rollup` gains a ledger-backed variant for the views that span
  runner and interactive. The step-based one stays for per-step detail.

## 6. What the dashboard shows

The cost figure on every view is shown as **runner + interactive**, with the
split visible.

- **Overview tiles:** "Tokens today" and "Spend today (est.)", each split
  runner / interactive. Cache reads are shown apart from the rest (§6.1).
- **Activity chart:** on the Overview and the board, tokens per hour (24 h
  window) or per day (7 / 30 d), stacked by source, then by board on hover.
  This is the "relative activity" view.
- **Card:** "$2.40 · 1.1M tokens today (runner 30%)" in the counts line; the
  "N sessions today" line from §8.3.
- **Packet page, Cost:** runner and sessions, per day; sessions listed with
  client, user, model, tokens, est. cost; plus the per-step table as now.
- **Statistics:** "By board", "By packet" and "By model" tables gain a source
  column; a new "Unattributed" row links to a list of the cwds it came from, so
  a missing rule shows up.
- **`wpk stats --ledger --by project|packet|day|hour|model|source [--since]`.**

### 6.1 Measuring "activity"

Raw tokens are dominated by cache reads (a long session re-reads its context
on every call). For **activity**, show **output + uncached input + cache
writes** ("work tokens"). Show cache reads separately, and include them in
**cost**, where they are priced lower. Both measures come from the same rows.

### 6.2 Pricing

- Add `price` to the `claude` profiles in `profiles.toml`, per model (input,
  output, cache_write, cache_read per million). Add a `cache_write_1h` key,
  since 1-hour writes cost more than 5-minute ones.
- Pick the price by the row's `model`, not by the profile that ran it.
- Label dollars "est." everywhere. On a subscription the money isn't the bill.
  The quota share (token-dashboard.md) is the real measure there, and stays on
  the runner steps that carry readings.

## 7. Checks

- **Ledger vs. steps:** for each settled runner step, the ledger's tokens for
  its session must equal `meta.json`'s, within the replies that straddle the
  step's ends. A mismatch is logged and counted on the Statistics page.
- **Re-read is idempotent:** resetting all cursors and re-collecting leaves
  `usage` unchanged (a test, and `wpk usage verify`).
- **Resumed and forked sessions:** a fixture with a resumed transcript counts
  each reply once.

## 8. Plan and status

Status at 2026-11-13. `docs/session-cost-plan.md` (S1–S5, done 2026-11-10) already
built part of this on the per-session store `usage/sessions/*.json`: hourly
per-model buckets for the sessions wpk binds, `prices.toml` and `cost.session_usd`,
and runner + sessions on the Cost tab, Statistics and Overview. The ledger
replaces that store and widens it to every transcript.

Found 2026-11-13: of 53 Claude transcripts active that day, 11 were in the
session store. The 27 in the work-packet repo itself, and those in `~`, `ivpm`
and `dv-flow-mgr`, were not. Overview "Spend today" showed the runner's $0.54
in the big figure; the $40 of recorded sessions was only in the small line.
Interim fix the same day: the figure is now runner + recorded sessions, split
below it, and the span figure counts sessions too (`dash/app.py` overview).

| # | Step | Status |
|---|------|--------|
| L0 | Probe: confirm resume/fork copy `message.id`s; measure the backfill time on the transcripts here; explain the unattributed sessions | done 2026-11-13 (§8.1) |
| L1 | `ledger.py`: schema (incl. `step`, `packet` and the labels of §2.3), add/replace with dedupe, attribution ranking, queries; tests | done 2026-11-13 (§8.2) |
| L2 | `ledger_collect.py`: walk, cursors, read new lines, bucket; a `wpk-ledger` thread in wpkd every 30 s; the first pass backfills | done 2026-11-13 |
| L2a | Import: `usage/sessions/*.json` (on every pass and every read, by mtime) and every step `meta.json` (on the first pass, then when a packet changes) | done 2026-11-13 |
| L2b | Runner step session ids and `step` rows: read from the journal's `step-start` and `meta.json` when a packet changes, not written by the runner (§8.2); `scribe.call_model` passes and records a `--session-id` (rule 2a) | done 2026-11-13 |
| L3 | Attribution rules 1, 2, 2a, 3, 4, 5 (run folder), 6 (the packet folder for the packet layout); sub-agents share their parent's id; labels copied in; sessions attributed again when the rules or the registered projects change; Codex rollouts | done 2026-11-13 (§8.3) |
| L4 | Prices: done as S3 (`prices.toml`, `[prices]`); reuse for ledger rows | done |
| L5 | Overview "Spend today" and span read the ledger's sessions and removed packets' steps. Activity chart (work tokens by source) on Statistics. The card line: not yet, see §8.3 | partly done |
| L6 | Cost tab, Statistics, board rows: sessions from the ledger; removed packets' steps from the ledger, by name. "Not in a project" on Statistics, by folder. The source split is the activity chart's (runner / your sessions / console and studio / wpk's own calls) | done 2026-11-13 |
| L7 | `wpk usage [show|collect|verify] --since --by source|project|packet|model|client|day|board|attribution` | done 2026-11-13 |
| L8 | Other hosts: `--push` to wpkd (after docs/multi-machine-plan.md) | later |
| L9 | Retire `usage/sessions/*.json` once nothing reads it | later |

### 8.1 L0 findings (2026-11-13)

Probe over this machine's `~/.claude/projects`: 2,251 transcripts (548 of
them sub-agent files), 1.7 GB, 449k lines, 162k assistant lines with usage,
78k distinct `message.id`s.

- **Dedupe is required, and last-wins is right.**
  - Within a file, 58k ids appear more than once. Claude Code writes one line
    per content block, all carrying the reply's usage. In 13.7k of them the
    usage differs between lines, and the last line always has the largest
    output count.
  - Summing every line counts output tokens 2.1× (133M vs. 62M) and cache
    reads 2.1× (23.3G vs. 11.0G).
  - Across files, 398 ids repeat, all within one project folder. 390 of these
    are under a different `sessionId`, which is a resume or fork copying the
    history. Only 6 have different final usage. 5 are shared between a main
    transcript and a sub-agent file.
  - So the dedupe key `(harness, message.id)` with replace (§5.1) holds. It
    must span files and sessions, as `seen` does. The first session to
    count an id keeps it.
- **Backfill is cheap.** A full pass that parses every usage line, with the
  page cache warm, took 3.4 s and 50 MB RSS. A cold first pass is bounded by
  reading 1.7 GB from disk. A background pass with a progress line (§5) is
  enough. No chunking scheme is needed beyond the per-file cursor.
  - The backfill reaches back only as far as Claude Code keeps transcripts
    (`cleanupPeriodDays`, default 30, judged by mtime). Here the transcripts
    begin on 2026-10-02. Older runner cost comes from the step `meta.json`
    import (L2a). After that, the ledger is the only copy.
- **Who the unrecorded sessions were.** 118 sessions were active 2026-11-12/13,
  and 15 were in `usage/sessions`. Of the 103 missing:
  - **91 were wpk's own model calls:** the status keeper (`scribe`, haiku),
    2 focus briefs (sonnet), all `entrypoint: sdk-cli`. They run in wpkd's
    cwd, the work-packet checkout, so rule 6 would file them as interactive
    work on that project. Rule 2a fixes this: `call_model` passes
    `--session-id` and records the call. Today's cost was about $0.94.
  - **6 were plain `claude` terminals** in the work-packet checkout with no
    packet (sessions like this one). Rule 6 gives the project with no packet.
    About $4.68 today.
  - **4 were runner steps** in `~/.wpk/runs/...`, covered by rule 1
    once L2b records step session ids. About $0.80 today.
- **By dollars, the gap is small today.** At list prices, the recorded
  sessions were about $95 of about $102 on 2026-11-13. The earlier "11 of 53
  transcripts" finding counts sessions, not spend. Most unrecorded sessions
  are short haiku calls. The ledger still matters because it keeps cost after
  a packet is removed (§2.3), and it labels what the store drops.

### 8.2 What was built, and where it differs from the design (2026-11-13)

- **Modules:** `src/work_packet/ledger.py` (the database) and
  `src/work_packet/ledger_collect.py` (the collector). They are flat modules
  like the rest of the package, not a `usage/` package. Tests are in
  `tests/test_ledger.py`.
- **Attribution is joined, not copied.** `usage` rows carry no project or
  wpid. Every query joins `session`, so re-attributing a session is one row.
  `session.how` ranks the rules (`ledger.HOW`), and a weaker rule never
  overwrites a stronger one.
- **The store is an input.** `usage/sessions/*.json` buckets come in as
  `origin = 'store'` and are re-read when a file's mtime changes. For one
  session and hour, transcript rows win. The store stays, because a host that
  shares `$WPK_HOME` but not `~/.claude` writes only there.
  - It also corrects a double count: the store held some runner sessions, and
    the Overview counted them as "your sessions". They are now `runner` by
    rule 1 and left out.
- **Runner steps are pulled, not pushed.** The collector reads a packet's
  steps (`stats.packet_steps`) and its journal's `step-start` session ids
  whenever the packet's journal, step folders or any `meta.json` change.
  - This covers failed attempts, nudged steps, studio steps and steps run on
    another host, with no change to the executor.
  - Packets no longer on disk are marked `gone = 1` and keep their rows.
- **Views:** live packets still read `meta.json`, which is per-step detail.
  The ledger adds:
  - the steps of packets that are gone (`ledger.gone_steps`, through
    `tokens.project_steps`), shown under their recorded name;
  - every session that isn't a runner's (`tokens.session_buckets` reads
    `ledger.buckets`);
  - today's runner cost of removed packets on the Overview (`app._gone_today`).

  So a packet's cost survives its removal, and nothing is counted twice.
- **A page never writes.** Views open the ledger read-only (`ledger.reader`). A store
  file the collector hasn't read since it changed is overlaid from the file
  itself. Only the collector writes.
- **The tests never read the host's transcripts.** `WPK_LEDGER_CLAUDE_DIR`
  names the folder to read, and `""` reads none. `conftest.py` sets `""`.
- **Measured here:** the first pass took 20–44 s for 2,203 files. It found
  78.5k replies, 1,181 steps ($473) and 52 packets, and the database is about
  17 MB. A later pass with nothing new takes under 0.1 s.
- **Not yet** (as of the first round; see §8.3 for what followed): rule 4,
  rule 2, Codex, the activity chart, the card line, the Unattributed row,
  `wpk usage verify`.

### 8.3 Second round (2026-11-13)

- **Rule 6 now covers the packet folder.** A packet-layout project is
  registered as `<folder>/.wpk`, and people work in `<folder>`. The
  folder matched nothing before, so terminals in `packets/fw-hdl-xls` and the
  like were unattributed. `_roots` uses `layout.packet_folder`.
- **Attributed again when things change.** The collector keeps a signature of
  the folder rules (`ledger_collect.RULES`) and the registered projects in
  `meta`. When it changes, every session a folder rule decided is attributed
  again, so registering a project claims its earlier sessions. On the data
  here this moved 47 sessions ($1,058 over 30 days) from "none" to their
  projects.
- **Rule 4** (`live_tags`): a live `claude` process of this user whose
  environment has `WPK_WPID` (and no `WPK_STEP`, which is the runner's) names
  the packet of the session given by `--resume` / `--session-id` on its command
  line, or else of the one session in its folder started after it. It ranks as
  `env`, between `store` and the folder rules. On this machine only runner
  processes carry `WPK_WPID` today, so it waits on terminals and editors wpk
  opens.
- **Rule 2** (`sync_console`): each console or studio conversation's
  `<home>/console/<id>/meta.json` names its session; read when it changes
  (pulled, like steps). Source `console` or `studio`, rank `console`.
- **Packet workspaces outside the run folder:** a step's worktrees are inside
  the run folder (`run_dir/work/<repo>`), and the packet folder is rule 6. The
  remaining places (the kickoff workspace, `.setup/smoke`) are under the
  project, so rule 6 has them; nothing more was needed.
- **Codex** (`read_codex_file`, `ledger.add_snapshot`): rollouts under
  `$CODEX_HOME/sessions/` (or `WPK_LEDGER_CODEX_DIR`). Usage is cumulative per
  thread, so the ledger keeps each thread's largest total (`thread` table) and
  counts only what a snapshot adds above it: a re-read or a copied rollout adds
  nothing. A sub-agent's rollout is its own thread in its root's session. `codex
  exec` (the runner) in a run folder ranks as `runner-cwd`. 25 rollouts here.
- **`wpk usage verify`** (§7):
  - *Steps:* steps and sessions are compared in linked groups, since a step can
    run in two sessions (the journal's `step-start` id and `meta.json`'s
    differ: 6 cases here) and a session can hold several steps. Here: 626
    groups match, 58 have more in the ledger (sub-agents, which `meta.json`
    leaves out), 12 had no transcript left, **0 have less**.
  - *Re-read:* every transcript is read from the start into an empty ledger and
    compared with the live one. Here: 2,263 transcripts, 2,473 hourly buckets,
    **0 differ**.
- **Statistics:** an activity chart, work tokens (output + uncached input +
  cache writes, §6.1) per hour (1 day) or per day, stacked by source, read from
  the ledger alone; and "Not in a project", the sessions no rule claimed, by
  folder. Both only for the board's owner (§9, privacy).
- **Not done:**
  - *The card line* ("$2.40 · 1.1M tokens today"). Cards are built on the
    board's hot path, and a per-card ledger read needs care there; it also
    puts money on every card, a design choice to make first.
  - *Runner activity needs transcripts.* The activity chart reads runner tokens
    from the ledger's transcripts, not `meta.json`, so a step run on a host
    whose `~/.claude` this one can't see shows in cost (from its step) but not
    in activity. Fixed by L8.

## 9. Open questions

- **Users.** On a shared board, whose session is it? The OS user owning the
  transcript is a start; a board login is better where the session came from a
  board launch.
- **Codex.** Its rollouts carry usage per turn in a different shape
  (`ide_sessions._codex_usage`). Same ledger; a second reader.
- **Retention.** Hourly rows forever, or roll up to days after 90 days? The
  table is small either way; decide when it isn't.
- **Privacy.** The ledger keeps no prompt text, only ids, cwds and counts. A
  cwd can still name a customer project, so `session.cwd` is shown only to the
  board's owner.
