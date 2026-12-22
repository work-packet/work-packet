# Focus brief review (2026-11-08)

Why the brief felt light and hard to act on, judged against what actually happened
from 11-07 09:00 to 11-08 21:00, and what to change. The code is in `src/work_packet/brief.py`.

## What happened vs what the brief showed

**What happened.** About 25 Claude sessions that you drove, plus about 70 automated ones.
- **Where the time went:**
  - sv-weave: about 6 sessions across 3 packets. Naming, design, the 0.1.0 release, the pitch and deck, and a market survey.
  - dv-solve / Verilator performance.
  - fw-picorv32 retiming research.
  - wpk tooling: about 7 sessions.
- **Finished but still open:** 5 packets.
- **Questions waiting:** 3 that are 9 to 11 days old, plus 2 asked inside sessions that never reached the board.
- **Not committed or not pushed:** in at least 5 places.
- **Deadline:** the pyvsc blog post publishes on 11-10, and the post isn't committed yet.

**What the brief showed:**
- Five runner events, each cut off at 120 characters.
- "Needs you" as counts only, with no names.
- Three focus picks, explained by board data ("untouched 10 days").
- One hand-off.
- Housekeeping: empty.

The brief describes the **board**, and the board covers only a small, partly stale part of
your day. Most of your work happened in sessions, and the brief can't see them.

## Problems, in order of cost

1. **The decision isn't shown.** pss-registers-up-planning is a yes/no question: "send request
   pssc-bind-in-repeat to pssc?". pssc-gen-enh is a choice between none, internal and all. The brief
   says "answering it lets the runner go on, untouched 10 days" and leaves Next blank, because
   `next` comes from the card's `intent` field and not from the question.
2. **Truncation hides the important part.** `views._line(n=120)` cuts gdb-multiarch's update before
   the actual question: "fast-forward main to b200607?".
3. **"Needs you" is only counts.** And 7 of its 10 "your turn" are open VS Code (web) or studio
   sessions, which don't ask anything of you.
4. **No "close these" section.** nextpnr (merge PR #1), yosys (push 3df131e, which isn't pushed yet),
   openroad (check the release run, decide about the bazel-prototype branch), sv-weave-uvm-setup
   (review) and fw-proto-axi-opus (reopened, nothing since) each need about a minute.
5. **Doesn't know what isn't committed.** The pyvsc post (due 11-10), the dv-flow-mgr fix, the ivpm
   3.10 floor, and the work-packet tree since f158350 are all unrecorded.
6. **Questions asked inside sessions are lost.** "Keep only the solver clauses that get reused?"
   (verilator-dvs-integ) and "split xls-conformance out of CI?" (fw-picorv32) were never recorded.
7. **Summaries and intents are wrong, and nothing flags it.**
   - verilator-dvs-integ: the board says "ready to commit", but the session says it causes 2 regressions.
   - fw-picorv32: the board says "pushed to main", but CI is red.
   - fw-hdl-xls: the intent is still "Claim GitHub org sv-weave", which was done a day ago.
8. **Housekeeping misses obvious items.** Five packets have unreadable status files. task2 has been
   paused since 10-25. Several packets were never started. `rot` only fires when a priority is set.
9. **Focus is per packet, but your work is per theme.** sv-weave is spread over sv-weave-setup,
   sv-weave-uvm-setup, fw-hdl-xls, fw-hdl-weave and fw-hdl-sv-weave. Nothing says "sv-weave took
   most of yesterday".
10. **Old questions just score higher.** After about a week, a question should turn into "answer
    it, or drop the packet" in Housekeeping, not keep showing up as "untouched N days".

## What today's brief should have said

```
Sun 08 Nov · Focus

Yesterday you: sv-weave (~9h: release 0.1.0, pitch/deck, fw-hdl fit) · dv-solve perf (~5h)
  · fw-picorv32 retiming/AES (~4h) · wpk tooling (~6h)

Decide (6, ~10 min)
  gdb-multiarch-ci   Fast-forward main to b200607? CI green on run 42509694703.   [yes] [no]
  pss-registers-up   Send request pssc-bind-in-repeat to pssc? (11 days)          [send] [drop]
  pssc-gen-enh       Rename 'bus' identifiers: none / internal / all? (9 days)
  dv-solve-research  Send request vlt-buffer-v2? (9 days)                         [send] [drop]
  fw-hdl-xls         Approve state/design.md (partition flow)? (21h)
  verilator-dvs      (asked in session) Keep only the solver clauses that get reused? 2 regressions open.

Close out (5, ~5 min)
  yosys-ci     3df131e committed but NOT pushed: push, merge, done
  nextpnr-ci   merge draft PR #1 (481d391), done
  openroad     release run 42446641156: check; keep bazel-prototype branch?
  sv-weave-uvm 0.1.0 on PyPI: read report, done
  fw-proto-axi-opus  reopened 11-07, nothing since: done again?

Uncommitted
  pyvsc-dataclasses  blog post (publishes Tue 11-10)        ← due
  dv-flow-mgr        plugin-registration fix (sv-weave needs it)
  ivpm               Python 3.10 floor (suite not run)
  work-packet        desktop, CI watch, https redirect, cancel, breadcrumbs since f158350

Suggested focus
  1. pyvsc-dataclasses: commit the post (due Tue)
  2. verilator-dvs-integ: the 2 regressions (dma_desc, nonoverlap) from the clause fix
  3. sv-weave: dv-flow-mgr fix → release (others are blocked on it)

Housekeeping
  5 packets with unreadable status.md (a, dv-flow-libhdlsim-err-parse, ...): fix or rm
  task2 paused since 10-25 · pyucis-autobin-max never started
  fw-hdl-xls intent is stale ("Claim GitHub org sv-weave": done 11-08)
```

## Changes, by value per effort

| # | Change | Where | Size |
|---|--------|-------|------|
| 1 | **Decide** section: the question itself, in full, with the options and its age, built from the memento's question and not the card's intent. Gives "Next" a value for question cards. | `brief.build`/`render`, `score` | S |
| 2 | **Close out** section: COMPLETED or review packets, with the concrete closing action from the report (push, merge PR, done). | `brief.build` | S |
| 3 | Never truncate a pending question. Give the newest update 300 characters. | `_overnight` | XS |
| 4 | Drop open IDE and studio sessions from "Needs you". Count only sessions waiting on a prompt. List names, not counts. | `build` needs loop | XS |
| 5 | **Uncommitted** section: check the git state of packet repos and the repos sessions touched (the hooks already know their cwd). Skip folders that aren't git repos. | new helper | M |
| 6 | **Yesterday you**: hours by packet and theme, from the session hooks' start and stop records. Also put unpacketed sessions (wpk, ivpm, ~) under a "no packet" line. | needs a session ledger | M |
| 7 | Session questions to packet: at session Stop, the scribe records any question left unanswered as a "you" item on the packet. | scribe / hooks | M |
| 8 | Housekeeping: unreadable packets, packets paused or never started for more than 7 days, intents older than the last checkpoint, questions older than 7 days ("answer or drop"), summary contradicting the latest session. | `build` | S–M |
| 9 | Group the focus picks by theme (board, tag, or shared repo) so related packets appear as one item. | `score`/`build` | M |
| 10 | In the dash, put answer and done buttons on Decide and Close out rows, so 10 minutes really clears them. | `overview.html` | S |

I'd start with 1 to 4 and 8 (all small, in `brief.py`). They would have turned today's brief into
a list of about 11 items you could finish in 15 minutes. Then 5 and 6, which add what happens in
sessions and outside the board.

## Revision: an agent writes the brief, the algorithm gathers for it

Today `brief.build` is all algorithm: a fixed score (priority, due date, question, age) and string
templates, with no model involved. That explains much of the list above. The score can rank, but it
can't spot that a summary contradicts a session, that five packets are one theme, or that the post
due on Tuesday matters more than a question that's 10 days old.

The split:

**1. Gather (algorithm, deterministic, cheap).** `brief.gather(home, since)` returns one JSON bundle:
- every open card: column, ball, the full text of any **open questions** with their options and age,
  intent, last checkpoint, report summary for COMPLETED packets, plan (priority, due date, estimate);
- runner events since the last brief (in full, not cut to 120 characters);
- **session digests**: one entry per session in the window (project or cwd, start and end, active
  minutes, what was asked, what got done, and questions left open). Use the scribe's draft where one
  exists. Otherwise ask a small model to summarize that session's transcript tail, once, and cache the
  result. This step does the compression: the brief agent never reads raw transcripts. It also covers
  sessions outside any packet (wpk, ivpm, `~`), which the scribe skips today;
- **git state** of each packet's repo and each cwd a session touched: dirty, ahead of upstream,
  unpushed branches (only for folders that are git repos);
- the last few briefs and your feedback on them (`brief.feedback`), so it doesn't repeat stale picks;
- the calendar part (`icsfeed`), if there is one.

The bundle is saved as `briefs/<day>.bundle.json`, so the dash can show what the brief was based on.

**2. Write (agent).** One `claude -p` call with no tools: the bundle plus a prompt that defines the
sections and the bar (each item says one action, who does it, and how long it takes; questions are
quoted with their options; group by theme; call out contradictions and deadlines; say plainly where
the time went). It returns **structured JSON**, not prose:
`{yesterday: [...], decide: [{project, wpid, question, options, age}], close_out: [...],
uncommitted: [...], focus: [{theme, projects, why, first_action}], housekeeping: [...], notes}`.

**3. Validate and render (algorithm).**
- Drop any item whose project or WPID isn't in the bundle, and any question that isn't open.
- `render` turns the JSON into Markdown, and the dash adds answer and done buttons to Decide and Close out rows.
- If the agent fails, or its JSON doesn't parse, the brief falls back to the current deterministic
  `build`, so there's always a brief.

**Details**
- Model: `[focus] model`, defaulting to sonnet. This is a judgment task, unlike the scribe's small
  model. Budget cap: about $0.50 per brief. Build it on the board's loop at `[focus] time`, so it's
  ready before you sit down. A "rebuild" button reruns it on demand.
- Feedback: the dash's 👍/👎 on items (`brief.say`) goes into the next bundle, so preferences carry
  over ("don't show me the edapack CI packets until they're green").
- Privacy: session content is only read when `[ide] sessions_scribe` is on, which is the same
  switch as today.

**Revised order:**
1. `gather` + bundle file, including the fixes for truncation and IDE counting (items 3, 4).
2. Agent writer + schema + validation + fallback.
3. Session digests for sessions outside packets, and git state (items 5, 6).
4. Session questions → packet items (item 7). Theme grouping (item 9) no longer needs code;
   the agent does it.
5. Dash buttons on the rows (item 10).

## Revision 2: proposed runs

Asked for on 11-08: besides saying what to do, the brief proposes runs you can start without
leaving the page. Each run is a packet and a self-contained instruction for the runner. You
tick the ones you want, edit the instruction if you like, and press Go. Each ticked packet then
gets a new batch (`actions.continue_`, the same as the board's Next batch), with a note naming
the brief.

- **Which packets.** Only those the runner can take: COMPLETED, PAUSED or FAILED, and not taken
  or in a studio. A question is answered under Decide instead.
- **Safety.** No run is ticked by default. A run that pushes, merges, releases or sends anything
  is marked ⇡. The prompt forbids anything destructive that the bundle doesn't show was
  decided. What the step may actually do is still governed by the packet's autonomy and
  allowed tools.
- **History.** Each run started this way is recorded in that day's brief: when, by whom, the
  instruction as sent, and the outcome. Past briefs on the Desk show what was started from
  them.

On 11-08 the model proposed 6 runs:
- push and merge the yosys eqy pin;
- merge nextpnr PR #1;
- check the openroad release run;
- a simbench measurement run for verilator-dvs;
- the 6 default constructor arguments in fw-hdl-weave;
- the pssc-requests release.
