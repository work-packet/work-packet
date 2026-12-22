# work-packet roadmap v2: the hand-off layer

Status: proposal for review (2026-11-06). Once accepted, it replaces the phase
list in `roadmap.md` as the product roadmap. (`roadmap.md` stays as the record
of the original design reasoning.) It schedules the design in `collaboration.md`
(phases C0-C7 and F1-F3) and folds in the open plans for triggers
(`triggers.md`), routines (`routines-and-outputs.md`), requests (`delegation.md`)
and work sessions (`work-sessions.md`).

## 1. Position

**work-packet is where work is tracked, handed over and planned when it moves
between people, agents and jobs.** Claude Code, Cursor, Copilot and the rest are
where the work *runs*. We don't compete with them on running many agents in
parallel. That market is crowded and turning into a commodity: worktree plus
kanban is now the minimum every tool offers.

**The way in is the farm IDE.** Click a task, get an LSF (or Slurm) job running
VS Code in the browser, opened on that task, over mutual TLS. No tickets, ssh
tunnels or platform team. It already works on a corporate LSF farm, and no other
tool offers it bottom-up (`positioning/competitive-position.md`). Its quality
(start time, reconnecting after a job expires, a GUI desktop for waveform
viewers) is protected in every milestone's gap budget (§5).

What is ours beyond that, and what this roadmap invests in:

1. **Interactions.** Hand-off and cooperation, in three pairings:
   - **human ↔ agent** (now): presence, attention, hand-off both ways, turnover;
   - **human ↔ human** (later): custody, assign, consult, review;
   - **agent ↔ agent** (later): requests, contracts, review, escalation.
2. **Connectors.** wpk notices work in the systems where it already lives
   (GitHub first), brings it in for prioritising and scheduling, acts on it, and
   reports back.
3. **Time.** One schedule for people and agents. Triggers, routines,
   reminders, deferred hand-offs, due dates and the night shift all go into the
   same agenda, and both people and agents react to it.

Under all three sits the packet: a durable unit that lives in files, has one
journal naming who did what, and is the same whoever worked on it.

### 1.1 Non-goals

- Being the best parallel-agent manager: worktree swarms, best-of-N UIs.
- A hosted cloud runner or cloud VMs. We stay self-hosted, on the user's machine
  or farm. Terragon's shutdown shows the risk of depending on a hosted runner.
- An IDE of our own beyond the studio. VS Code is where you edit.
- Replacing a team's issue tracker. We connect to GitHub, Jira or Linear; we
  don't become one.

### 1.2 What "differentiated" must mean in practice

Each milestone below states the claim it proves, and its exit test is a use
case no other tool handles today. If a milestone's work only brings us level
with others, it is a **gap-closer** and goes in §5, with a budget, not in the
main line.

## 2. Where we stand (2026-11-06)

| Area | State |
|---|---|
| Runner, scheduler, farm (slurm), budgets, stats | Built and in daily use. |
| Board, packet page, Compose, shells, console, studio v1 | Built. Studio v2 V0-V1 not yet committed. |
| VS Code: web and desktop launch, job-hosted IDE over mTLS, localhost forwarding | Built. |
| VS Code session monitoring | Built for the web IDE only. Not committed. Turn state is wrong for interactive sessions (`collaboration.md` §1). |
| Checkpoint, scribe, `/wpk-checkpoint` skill | Built. Not committed. |
| GitHub/Forgejo: repo search, issue starter, watchers, `wpk pr` | Built. One way only: an issue becomes a packet, with no triage, no feedback and no sync. |
| Requests (packet → another project's packet) | Built (`requests.py`). Approval by the owner. |
| Triggers, routines, notifications, digest | Designed (`triggers.md` T1-T6, `routines-and-outputs.md` R5). Not built. |
| Human-centred model (presence, ball, inbox, planning) | Designed in `collaboration.md`. Not built. |
| Multi-user | Not started. A tailnet login exists. `unix-login.md` is a design. |

Outside checkpoint already set (`positioning-survey.md` §7): **2026-12-21**,
5-10 outside users, **at least one hand-off between two people.** This
roadmap is ordered so that date can be met (§4, M3).

## 3. The three pillars in more detail

### 3.1 Interactions

Every interaction is a **hand-off** of some kind: a recorded move of the ball,
from one party to another, carrying a note. The same five verbs serve every
pairing:

| Verb | Human → agent | Agent → human | Human → human | Agent → agent |
|---|---|---|---|---|
| **hand off** (you do it) | hand to runner | (n/a) | assign | request (`delegation.md`) |
| **ask** (answer me) | note or question to a session | question, permission, plan approval | consult | request with `answer only` |
| **review** (check this) | (n/a) | review item with evidence | review request | reviewer agent |
| **take back** | open it (presence) | (n/a) | reclaim | cancel or recall a request |
| **turn over** (end of shift) | checkpoint | step summary | custody hand-over with note | result note |

Building one hand-off record, one inbox, and one "whose ball" fact, and then
adding parties, is what makes the later pairings cheap. The data model shouldn't
mention "human" or "agent" except in the actor field.

### 3.2 Connectors

A connector is a plugin (`plugins.py`, the same mechanism as starters) that
offers up to four things:

| Capability | Meaning | GitHub example |
|---|---|---|
| **notice** | Find work and events that concern you (poll or webhook) | Issues with a label or assigned to you; review requests; failing CI on your PRs; mentions (Notifications API) |
| **bring in** | Turn an item into an Inbox entry, a packet, or an attention item on an existing packet | Issue → Inbox. Accepting it makes a packet with the issue starter. A review request → **review** item. CI failure → **failure** item on the packet that owns the branch. |
| **map** | Keep agreed fields in step both ways, with clear ownership | Milestone → `plan.due` (proposed); labels ↔ priority/area (optional); assignee ↔ owner |
| **act and report** | Do things outside on the packet's behalf, and say so in the journal | Comment a summary on hand-off or result (opt-in); open or update the PR (`wpk pr`); close the issue on Done; apply labels |

Rules:

- **Bring in through Inbox, not straight to the board.** Today's watchers make a
  packet per new issue (`watch.py`). That stays as an option per watcher
  (`mode = "auto"`). The default becomes `mode = "inbox"`: accept, decline, merge
  or snooze.
- **Ownership is explicit per field.** The issue's open/closed state belongs to
  GitHub. Plan fields belong to the person. A mapped field records who wrote it
  last, and any conflict becomes a **decision** item. wpk never silently
  overwrites either side.
- **Outbound actions are announced and logged.** Each comment, label or close
  that a connector makes is a journal entry with a link, so it can be audited.
  The first outbound action on a repo asks for confirmation once; after that
  it is a board setting.
- **Polling first.** Self-hosted boards on a tailnet often can't receive
  webhooks. Use conditional requests (ETag) and the Notifications API to stay
  within rate limits. Webhooks come later, through a relay if needed.

Order of connectors:
- **GitHub**, complete.
- **Forgejo**, to parity (the user's own forge).
- **Outbound notification**: ntfy, email, then Slack.
- **Calendar (ICS)**: in and out.
- **CI** as an event source. GitHub Actions comes from the GitHub connector.
- **MCP server**, to expose wpk to any agent (M5).
- **Jira, Linear**: by demand. For the HW and DV audience Jira is probably the
  more common (decision D4).

### 3.3 Time: one agenda

Every "something should happen later" becomes an **agenda entry**:

```toml
[[agenda]]
when    = "weekday 08:30" | "2026-11-14T17:00" | "event:github.ci_failed" | "after:presence" | "after:job regress-7"
target  = "runner" | "person" | "decision"
packet  = "dma-bug"          # or a board, for routines
action  = "handoff" | "remind" | "brief" | "check"
text    = "Run regress-dma with the fix"
```

This absorbs:

| Today or designed | As an agenda entry |
|---|---|
| Triggers (`triggers.md`) | `target = runner`, time or event |
| Routines (`routines-and-outputs.md`) | runner, time, publishes outputs |
| Runner `SLEEPING` / `wake_at` | runner, time (kept internally as it is) |
| `resume: wait children` (`waiting-v1.md`) | runner, `after:` event |
| Hand-off "after I leave" (`collaboration.md` W4) | runner, `after:presence` |
| Snooze an attention item | person, time or "on activity" |
| Reminders and ticklers ("revisit Tuesday") | **new**: person |
| Due-date alarms, at-risk checks | decision, computed |
| Daily brief, shutdown, weekly review | person, time |
| Agent follow-ups ("check CI in 30 min, tell owner if red") | runner or person, time or event; written by an agent through a skill or MCP |

What that gives:

- **Agents can schedule things for people, and people for agents**, through one
  mechanism, with autonomy and presence respected (`collaboration.md` §4.4,
  §5.3).
- **Coming up** on Desk, and a calendar view on the board, show the whole
  agenda: what the runner will do tonight, what you meant to look at Tuesday,
  what is due Friday.
- **ICS feed out.** Due dates, scheduled runs and reminders can be subscribed to
  from your own calendar. Your agents' schedule shows next to your meetings.
- **ICS in** (later). Meetings shape the brief ("45 min before your 11:00") and
  quiet hours for push.

## 4. Milestones

Each milestone is usable on its own. Dates assume one maintainer working with
agents, and are targets, not commitments.

### M0. Land what is in flight (to 2026-11-14)

- Commit and stabilise: VS Code monitoring, checkpoint, scribe, skills, studio
  v2 V0-V1, and the uncommitted dash changes.
- `collaboration.md` C0 spike: per-folder Claude hooks (`.claude/settings.local.json`)
  in the VS Code extension and the terminal; the `Notification` matchers
  (`permission_prompt`, `idle_prompt`); Codex `notify`; counting web IDE
  WebSocket attachments.

**Exit:** main is clean; the spike's results are written up, and C2's design is
confirmed or changed.

### M1. The board tells the truth (to 2026-11-28)

Human ↔ agent, part 1. `collaboration.md` C1 + C2.

- Derived facts in `views.py`: lifecycle, driver, ball, autonomy. New columns and
  wording. *Parked* replaces Paused and Setting up. **Mark done.** Checkpoint
  works in every state. Real actors in the card thread.
- Presence records and `wpk _hook`. In interactive sessions, `end_turn` means
  waiting. **blocked** comes from `Notification`. A presence gate in the
  scheduler replaces "Pause and open".
- A typed inbox (minimal) on today's Overview: question, blocked, your turn,
  review, failure.

**Proves:** attention for sessions you started yourself and for work you do by
hand. No other tool attributes a Claude session you started in desktop VS Code
or a farm job to a unit of work, and flags it as waiting on you.

**Exit:** a week of real use in which the board never shows *Paused* or
*Setting up* while you're working, and a blocked Claude shows on the board
within a minute, from web VS Code, desktop VS Code and a terminal.

### M2. Hand-off both ways (to 2026-12-12)

Human ↔ agent, part 2. `collaboration.md` C3 + C5.

- New packet: *start by* VS Code, studio or the runner. **Open ▾** on every card.
- Hand-off dialog: a pre-flight check (the readiness checks move here), uncommitted
  changes (commit WIP, include, or later split), a "context so far" draft from
  the last checkpoint, and **after I leave** (the first agenda entry, an
  `after:presence` hand-off).
- `/wpk-handoff`, `/wpk-note` and `/wpk-done` skills for use inside any Claude
  session.
- A SessionStart briefing for every interactive session. Notes delivered to
  interactive sessions on their next prompt.
- Review item with evidence: diff since hand-off, tests and checks, cost.
  **Continue the runner's conversation** in VS Code
  (`claude --resume --fork-session`).

**Proves:** turnover in both directions without leaving where you work. You hand
off from inside your Claude session, and the runner's results return with
context to your VS Code. Elsewhere, hand-offs between local and cloud are
one-way, or force a clean git state.

**Exit:** real-model checks (Sonnet) for: start by hand → hand off from VS Code
→ runner finishes → review → continue in VS Code. No CLI used.

### M3. Bring the work in: GitHub connector v2 and planning (to 2026-12-21, outside checkpoint)

Connectors, part 1, plus `collaboration.md` F1.

- The connector interface (notice, bring in, map, act) over `forges.py`.
  GitHub and Forgejo implement it.
- **Inbox and triage:** watcher `mode = "inbox"` by default. Accept, decline,
  merge into an existing packet, or snooze (until a date or new activity). Quick
  capture from the board, the phone and `/wpk-todo`.
- **Planning fields** in the card: priority (now, next, later, someday) with a
  limit on *now*, rank, due, blocked by, area. Priority sets the runner's class.
- **GitHub into the ball:**
  - review requests on others' PRs become **review** items;
  - failing CI on a packet's branch becomes a **failure** item;
  - "waiting on CI" or "waiting on reviewer" shows as ball *external*;
  - a milestone's due date is offered as `plan.due`.
- **Report back** (opt-in per board): on hand-off and result, a short comment on
  the issue; on Done, close or link the issue and PR.
- **Minimal human ↔ human hand-off**, to meet the checkpoint: `wpk export` /
  `import` of a packet with a **turnover note**, plus "assign to @user" through
  the GitHub assignee and a comment that links the exported packet.
  This is the shift-turnover claim in its smallest form (M6 does the real
  version).

**Proves:** prioritisation and action across GitHub and your own work in one
place. GitHub knows the issues, not your sessions or agents. Agent tools know
the agents, not your priorities.

**Exit:** for two weeks, one board's repos are triaged entirely from wpk. One
outside user hands a packet to another person.

### M4. Time: one agenda, the brief, Desk (January 2027)

Scheduling, plus `collaboration.md` C4, C6 and F2. Triggers T1-T6 are rebuilt as
agenda entries.

- `agenda` storage and evaluation (in `wpkd` and `wpk tick`), with time, event
  (connector events, job end, child done, presence), and three targets: runner,
  person, decision. A record of every firing, for the dashboard's history.
- Person targets: reminders, ticklers, snooze, at-risk alarms. Runner targets:
  triggers, routines, deferred hand-offs. Both obey autonomy and presence.
- Agents write agenda entries through a skill or MCP ("check CI in 30 min; if
  red, tell the owner").
- **Desk:** a Today strip, the typed inbox with inline actions, In progress
  (people, agents and jobs), Since you were last here, Coming up (the agenda), a
  Timeline tab, and cost split between runner and sessions.
- **Daily focus brief** (as a routine packet), **end-of-day shutdown** with
  **load the night shift**.
- **Push:** ntfy or email for blockers past a threshold and for the brief, with
  quiet hours. A phone view showing the brief, the inbox and capture.
- **ICS feed out.**

**Proves:** one schedule that people and agents both act on. Agents' schedules
appear in your calendar; your reminders and the runner's night shift sit in one
agenda.

**Exit:** for two weeks the brief is the first thing you read each day, and the
night shift runs at least 5 times with its results reviewed in the morning.

### M5. Agent ↔ agent (Q1 2027)

- **Requests v2:** packet-to-packet requests become first-class hand-offs, with a
  **contract** (brief, done-when, result, budget) and states that map onto A2A
  task states (`packet-card.md` §6.1). They work across boards. When the owner's
  approval is required, it appears in the inbox.
- **Reviewer agents:** review level *agent then human*. A fresh-context reviewer
  step checks a runner task before it reaches you, and its findings go into the
  review item (writer/reviewer, Jules' Planning Critic).
- **Escalation chain:** a child or delegate that asks a question goes to its
  parent agent first. It reaches the person only if the parent can't answer, or
  if the question is in a class that always goes to the person (spend, scope,
  anything outside).
- **MCP server:** wpk's verbs (read the packet and brief, checkpoint, request,
  agenda, capture, hand off) are offered to any MCP-capable agent. Agents in
  other tools (Claude Code anywhere, Codex, Cursor) can then take part as
  parties, not only ones the runner starts.
- **Split** (`collaboration.md` C7): the runner works in a worktree or copy while
  you or another agent work in the packet. The result comes back as a review.
  This is the one concurrency feature we need, and it is needed for safe
  agent ↔ agent fan-out within a packet.

**Proves:** agents that hand work to each other with contracts, audit and a
person at the right point. Elsewhere this is either hidden inside one vendor's
orchestrator or a framework you assemble yourself.

### M6. Human ↔ human (Q2 2027)

- **Owner live, multi-user boards:** per-person identity (tailnet identity, Unix
  login, `unix-login.md`), per-person Desk, inbox and brief, and permissions
  (owner, collaborator, viewer).
- **Assign / consult / review between people.** These are the same hand-off
  records as M5, with a person as the target. A turnover note is required on
  assign; the scribe drafts it.
- **Custody with history:** who held the packet, when, and what each handed over.
  The shift-turnover thesis in full.
- **Shared presence:** "Alice is in this packet (VS Code)" stops two people
  working against each other. The same rule that defers the runner gives a
  warning between people.
- **GitHub mapping:** reviewers and assignees two ways. Mentions become inbox
  items.
- **Open packet format v1:** publish the spec, so a packet can move between
  installations and organisations (`positioning-survey.md` §7).

**Proves:** handing over work between people in a way that carries context,
agents and history with it. Ticket systems hand over a title and a thread.

### Later (unscheduled)

- Jira and Linear connectors (D4 decides the order).
- ICS in (calendar-aware brief and quiet hours).
- Learning from corrections: promoting repeated notes into skills or starters.
- Estimates against actuals, and deadline forecasts with calibration per person.
- A VS Code extension: status bar inbox, checkpoint, hand-off, answer.
- Board milestones with a burn-down covering both people and agents. Status and
  standup drafts.
- Webhook relay for connectors.

## 5. Closing gaps (budgeted, not the main line)

Areas where we trail others. Each gets a fixed slice (about 20% of each
milestone), enough to stop it from blocking adoption, not to lead.

| Gap | Who's ahead | Target | When |
|---|---|---|---|
| Farm IDE polish: start time, the wait shown while the job pends, "resume this task in a new job" after expiry | (we lead; keep it that way) | First-day experience for a colleague | M1-M2 |
| GUI apps on the node (noVNC desktop for Verdi, SimVision and other X11 tools), with the same job, proxy and mTLS, started on demand (`desktop.md`) | OOD, Altair, LSF Application Center | DV engineers daily | M3-M4 |
| Review UX (diff viewer, per-file comments that become notes, accept or reject) | Codex app, Zed, Conductor | A diff view on the review item, comments that become notes for the next step | M2-M4 |
| Steering mid-run | Copilot, Antigravity, Agent View | Notes at the next tool call (built), plus reply in place for board-hosted sessions | M2 |
| Phone | Cursor, Claude, Copilot apps | A responsive phone view (brief, inbox, capture), push | M4 |
| Onboarding and packaging | All hosted tools | `pipx install work-packet`, `wpk setup` finishing in under 10 minutes, a first-run tour on Desk | M3 (needed for outside users) |
| Reliability under real use | (n/a) | Faults survived (`faults.py`), crash-safe agenda, connector rate limits handled | Continuous |
| Several agents in one packet | Conductor, claude-squad | Split (M5). Otherwise packets are our unit of parallelism. | M5 |
| Team features | Linear, GitHub | M6 | M6 |
| Docs | (n/a) | A user guide built around the workflows in `collaboration.md` §6, not the commands | M3, then continuous |

## 6. Risks

| Risk | Mitigation |
|---|---|
| Claude Code builds the same thing (Agent View, Projects, scheduled tasks) | Stay harness-neutral (Codex already works). Our depth is in hand-offs, farm and HPC, connectors and planning, not the session list. Integrate through hooks and MCP; don't fight the session UI. |
| The hooks API changes, or the VS Code extension ignores per-folder hooks | The M0 spike. Keep the transcript-reading monitor as a fallback. Isolate it in `hookcmd.py`. |
| Spreading across three pillars at once | Strict order: human ↔ agent before connectors and time before agent ↔ agent and human ↔ human. Later pillars reuse the hand-off record rather than adding new models. |
| Connectors that write outside surprise people | Opt-in per board, ask once, log every action with a link. |
| One maintainer | Agents build most of it (dogfooding). The milestones are small. Gap-closers have a fixed budget. |
| Privacy (reading sessions, outbound comments) | The rules in `collaboration.md` §10 stay. Content is read only with opt-in. |

## 7. Measures

Leading indicators taken from wpk's own data, shown on a Stats page:

- **Time to notice:** from a blocked or question event to you acting. Target
  under 10 minutes during working hours.
- **Stale attention:** inbox items older than a day.
- **Hand-offs per week**, by pairing (human → agent, agent → human, later the
  others), and the share that come back without a "redo".
- **Work done by hand that is recorded:** packets with presence but no checkpoint
  in 24 hours (should trend to 0 with the scribe).
- **Brief use:** briefs opened, and focus items acted on the same day.
- **Night shift yield:** runner tasks started overnight and accepted the next day.
- **Outside:** active users, packets handed between people (checkpoint
  2026-12-21).

## 8. Decisions for review

| # | Decision | Recommendation |
|---|---|---|
| D1 | Does this file replace `roadmap.md`'s phases as the roadmap? | Yes. Keep `roadmap.md` as history, with a pointer here. |
| D2 | Watchers default to Inbox rather than auto-creating packets? | Yes. `mode = "auto"` stays available per watcher. |
| D3 | Rebuild triggers (T1-T6) as agenda entries rather than a separate `triggers.toml`? | Yes. One schedule. `triggers.md` §3-§6 (busy handling, missed firings, recording) carry over unchanged. |
| D4 | After GitHub and Forgejo, Jira or Linear first? | Jira, for the HW and DV audience, but only once an outside user asks for it. |
| D5 | Pull a minimal human ↔ human hand-off (export/import plus turnover note) into M3 for the 2026-12-21 checkpoint? | Yes. It is small, and it is the claim the checkpoint tests. |
| D6 | An MCP server in M5, or earlier? | M5. Skills cover our own sessions until then. Move it earlier if an outside user needs a non-Claude agent to take part. |
| D7 | Outbound GitHub comments: opt-in per board, or per packet? | Per board, with a per-packet off switch. |
| D8 | Agenda entries in the board's TOML, or per packet? | Per packet (`.work-packet/agenda.toml`) for packet entries, the board's TOML for routines. The derived view merges them. This follows "packets are self-contained". |
