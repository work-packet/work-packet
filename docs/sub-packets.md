# Sub-packets: a master packet, its check-ins, and who may push

Status: **S1 (the push guard) and S2 (parent links, note senders) and the
planning rule (§8) built and installed 2026-12-22. S3 (check-ins) built and installed 2026-12-22;
no real check-in has run yet. S4, S5 and worktree children are a proposal.** Next: S4.
The package before S3 is in `/packets/opt/wpk-pkg-backup-0897e9d`; the install before S2 in `/packets/opt/wpk-venv-backup-20261222`.
Builds on `agent-dispatch.md` (dispatch), `delegation.md` (requests), `waiting-v1.md` (waits) and
`parallel-packets-research.md` (children in one repo).

## 1. What happened: covsight-planning

`covsight-planning` wrote a roadmap in an interactive session, then dispatched phase 0 as one batch
(`b-20261222-1805-25ca`) to four packets in four repos. Times are UTC, 2026-12-22.

| Packet | Work | Finished | Result |
|---|---|---|---|
| covsight-core-trust | plan steps 1-4 | 18:26, again 18:46 | covsight-core 0.2.3 on PyPI and npm |
| covsight-site-truth | step 11 | 18:18, again 18:51 | site and org page live |
| sphinx-covsight-ci | step 12 | 18:58 | CI green, 0.1.1 on PyPI |
| covsight-trust | steps 5-10, 13 | 19:10 | covsight 0.3.1 on PyPI |

Dispatch, scheduling and the work itself went well. What did not:

1. **Nobody told the planner.** It has been parked since 18:28 with "Next: check the 0.2.3 and 0.3.1
   releases, then plan phase 1". Both releases are out.
2. **The link to the planner was lost.** All four say `[origin] by = "user"`, and the planner's journal
   has no `dispatched` record. `cli._lineage` and `_record_dispatch` read only `$WPK_WPID`; other commands
   fall back to the packet whose folder you are in (`cli._packet`). No packet under `/packets` has
   a `packet:` origin, so this has not worked in practice yet.
3. **A result that did arrive is sitting unread.** sphinx-covsight-ci sent a request for a
   sphinx-systemverilog fix and completed at 18:58. The answer came at 19:05: 0.8.1 is out and the `<0.7`
   pin can go. It is in the mailbox of a COMPLETED packet, whose report still says "the fix is still out".
   `requests.deliver` wakes only a SLEEPING requester.
4. **Findings had no reader.** The four reports list about 20 open items. Several belong in the roadmap:
   npm cannot open files written by the Python package; closure reads CLOSED when a mapped test never ran;
   covergroups in nested instances are missing from every view.
5. **The dependency was prose.** covsight-trust was told to look in core-trust's folder for commits, and to
   stop if they were not there. It had enough independent work to never hit that. With less, it would have
   stopped and waited for you.
6. **Permission changed half-way.** The objectives said "do not push, tag or release". The grant in
   `boards/covsight.md` came after core-trust and site-truth had finished, so each needed a
   second hand-off just to publish.

## 2. Sub-packets

A **sub-packet** is a full packet (own folder, repo, board page) with a parent.

Built (`lineage.py`):

- **Record:** `[origin] parent = "<wpid>"`. Not `status.md`'s `parent`, which means a child inside the same
  project (`check.py` enforces that). A packet that only says `by = "packet:..."` counts as a sub-packet too.
- **Default:** a dispatch from inside a packet makes sub-packets: `$WPK_WPID`, else, for an agent, the packet
  whose folder it is in (what covsight-planning needed). `--sibling` opts out; `--parent <packet>` names another.
  A person typing `wpk start` in a packet's folder gets plain packets, as before.
- **Requests too:** a packet made by a request (`requests.py`) is a sub-packet of the one that asked, on its board, so
  that board's notes reach it. A request to a packet that already exists changes neither. The first phase 1 packets
  (covsight-core-provenance, covsight-runs, covsight-view) were made without this on `main`, and moved by hand.
- **Adopt:** `wpk parent <packet> <parent>` links existing ones, `--none` unlinks, and with only a packet it shows
  its parent and subs. The covsight four are linked.
- **Folders do not nest** for dispatched packets: they stay in `/packets/<board>/<name>`. A packet made by a request is
  kept in the folder of the one that asked (§10).
- **Board:** the parent's card has one roll-up line ("4 subs: 1 asking, 3 done"); a sub's card says `↳ parent`. Subs
  keep their own column, so a question is not hidden. `/b/<board>?parent=<name>` shows one family.
- **Closing** a parent with open subs is refused unless they are closed with it.
- **Limits:** `[dispatch] max_depth = 2` and `max_open = 8` (unfinished subs of one parent).

The existing `spawn` children stay as they are: several workers in one repo. Sub-packets are for several repos.

## 3. Check-in

### Who a note is from (built)

Every mailbox note used to reach a step as "Notes from the owner", which overrides its instruction, a request's
result included. A note now has a sender:

| Kind | Sent by | What it can do |
|---|---|---|
| owner | you, the board, or your own session in that packet | overrides the instruction |
| parent | an agent working for the parent packet | changes the task; cannot grant push, merge, release or spending |
| peer, result | any other packet; what a request brought back | information only |

`wpk note` works the sender out. A session passing on your words to another packet adds `--owner`; a runner step
cannot. This is a label, not a lock: an interactive agent could misuse `--owner`. Only owner notes count as
your corrections in `learn.py`.

### What a brief must say (built)

Request briefs and dispatched objectives have a section **Constraints and decisions already made**, each with
its reason.

### The check-in step (built, S3)

`checkin.py`, run by the scheduler on each pass. When a sub-packet finishes, fails, asks a question or is stopped
by a limit, its parent gets a note of kind `sub`: outcome, deliverables, open items, the path to the report.
Every stop is reported once, not only the first batch. If a request already brings the result back, that note is the one.

| The parent is | What happens |
|---|---|
| open in your session | the note shows at your next prompt; no runner step |
| running | the note reaches this step or the next |
| sleeping | it wakes; if it waits for named requests, only for trouble |
| completed, or never handed to the runner | a **check-in step** runs |
| paused by you, claimed, taken, failed, or waiting for your answer | it only keeps the note |

### When a person changes a sub's state (built 2026-12-23)

`transitions.py`. The table above also holds when someone changes the sub's state, on the board, with `wpk`, or by closing it:

| Change | The parent |
|---|---|
| marked done | wakes, or gets a check-in step, and looks at its plan again. It does not review that work: you accepted it |
| dropped | the same, to find what depended on it |
| opened again, or given new work after it was done | gets a note for its next step; nothing starts |
| paused, resumed, claimed | nothing: opening a packet in an editor does that many times a day |

- **One wake for many:** it waits until nothing has changed for a minute. A change taken back within that minute is no news.
- **It ends a wait.** If the parent asked the sub for the work, your "done" is the answer to that request, also when you did the work
  by hand and no runner step ever finished it. Before, such a parent slept until its timer.
- **Not told:** what the parent did itself, and a parent that is done.

### More on check-ins

- **When:** at once for a failure, a question or a limit. Otherwise once, when no sub is still going. On the covsight
  sequence that makes two (`test_the_covsight_sequence`).
- **What it does:** reads the reports, runs their checks, updates the plan, then sends approved work, asks you, waits
  or finishes. The outline stays; the old report moves to `state/history/`. It leaves a sub's question to you.
- **What it may start alone:** only what you approved by name. A question can carry `plan: [{item, to, repo}]`, shown on
  the board as "A yes lets it start these without asking again". After a yes, a step sends the item with
  `send: [<request id>]` and `item:` in the brief. wpk checks the item, the packet and the repos against your answer,
  and refuses anything else. A later "no" takes it back. It gives no permission to push, merge or release.
- **Limits, counted since you last set the parent going:** `[dispatch] max_checkins = 6` and `checkin_budget_usd = 50`
  for the parent and everything under it (0: no limit). Past either, the check-in becomes a question to you, and
  approved items are no longer sent. The budget is checked before a check-in or a send; it does not stop running subs.
- **Off switch:** `wpk set <packet> checkin=note`, or `[dispatch] checkin = "note"` for all: it asks you first each time.
- **A step cannot act as you:** `wpk answer`, `handoff`, `resume`, `next` and `request send|done|cancel` refuse in a
  runner step. Like the note labels, this is not a lock.
- **Installing it starts nothing old:** stops and notes from before the first pass count as known. So does a stop from
  before `wpk parent` linked the packet.

The same path fixes item 3 of §1: a request's result now starts a stopped requester. A wake by wpk itself also no
longer lifts a usage-limit hold, which a returning request used to do.

## 4. Dependencies and messages between subs

covsight-trust had two different dependencies on core-trust: its *commits* (to test against) and its
*release* (to publish). "Start B after A completes" covers neither well, so:

- **A missing packet is not a finished one.** `waiting._done` counts a child that is gone as done. `packet:`
  targets must not: gone, failed, or completed without the milestone all go to the parent to decide.
- **Milestones.** A packet announces a named one: `wpk signal released -m "0.2.3 on PyPI"`. Completion is
  the built-in milestone `done`.
- **Hold the start:** recipe key `"after": ["covsight-core-trust@released"]`.
- **Wait part-way:** `resume: wait packet:covsight-core-trust@released`, one more target kind in
  `waiting.resolve`.
- **Failure:** if the packet waited on fails or completes without the milestone, the waiter's parent is
  woken to decide. No one waits forever.
- **Cycles** are refused at dispatch.
- **Messages between siblings: not yet.** Milestones cover what covsight needed. Add them only if S5 shows a
  need; they would arrive as `peer` notes. A parent's note to a running sub works now (§3).

## 5. Commit and push

### Where the rule lived before S1

| Place | Reaches | Strength |
|---|---|---|
| `~/.claude/CLAUDE.md`, "NEVER commit or push" | your interactive sessions only; steps run with `--setting-sources ""` | text |
| `instruct-*.md`, `protocol.md`, the `wpk-dispatch` skill | some steps and dispatched objectives | text |
| `bghook.py` | steps of packets that have `[deliver]` | enforced |
| `boards/covsight.md` | steps of packets on that board | text, grants |

**So a runner step in a Verilator packet is not blocked from pushing.** I fed the hook
`git push origin mballance/class-debug`: without `[deliver]` it lets it through, and no packet in
`/packets/verilator` has `[deliver]`. The blanket rule annoys you elsewhere and does not guard the case it was
written for.

### The new rule

Refused, for agents and for wpk's own delivery:

1. Any push to `mballance/verilator` on a branch that has an **open PR**, drafts included.
2. Any push to `verilator/verilator` itself. Your GitHub token has push rights there.
3. Opening, reopening, marking ready or merging a PR on `verilator/verilator`: opening one starts the same CI
   and notifies the same people.
4. Any push to either repo when the PR lookup fails.

Everything else may be committed and pushed when the task calls for it. Force pushes, moved tags and
releases still need a grant such as `boards/covsight.md`.

Items 2 to 4 go beyond what you asked. Without them the rule has holes.

**How a PR is found:** the PRs belong to `verilator/verilator`, so listing PRs on the fork finds nothing. The
lookup is `repos/verilator/verilator/pulls?state=open&head=mballance:<branch>`, done at push time, because
a branch can gain a PR at any moment. Today you have no open PRs there, so rule 1 currently blocks no branch.

### Enforcement (built 2026-12-22)

`guard.py`; the repos are listed in `$WPK_HOME/guard.toml` (its own file: a server that does not know the section
would reject it in `config.toml`). `wpk guard [status|install|remove]` shows and sets up the hooks on a host.

- **Bash hook.** Every runner step has it, through `bghook.py`. Your interactive sessions have it through
  `~/.claude/settings.json`. It refuses with the reason, and also refuses `--no-verify` and `core.hooksPath` in
  these repos, `gh pr create|reopen|ready|merge|update-branch`, and the `gh api` calls that do the same.
- **Git `pre-push` hook**, in every clone that has one of these remotes, present and future: conditional includes
  in `~/.gitconfig` (`includeIf "hasconfig:remote.*.url:..."`), nothing written in the clones. It covers aliases and
  scripts. It acts only when an agent runs git, and then runs the clone's own hook. A clone's own
  `reference-transaction` or `post-index-change` hook would not run.
- **`deliver.py` and `pr.py`** check before a push nobody pressed a button for. Push now and Open PR still work.

`wpk guard allow <branch>` lets one agent push through within the hour, and `--pr` one pull request action. It
refuses to run for an agent. Pushes to `verilator/verilator` cannot be allowed; make those yourself.

Not covered: a raw HTTP call to GitHub (`curl`).

### Text for `~/.claude/CLAUDE.md`

> - Commit and push when the task calls for it. Never force-push, move a tag, or release without my say-so
>   or a board note that grants it.
> - **Verilator is the exception.** Never push to `verilator/verilator`, to a `mballance/verilator` branch
>   with an open PR, or open or change a PR there, unless I say so in that message. It starts hours of CI and
>   notifies many people. If you cannot tell whether a branch has a PR, do not push.

## 6. Order of work

| | What | Check |
|---|---|---|
| S1 (done) | Push guard, then the CLAUDE.md, skill and prompt wording | fake remotes: PR branch, plain branch, upstream, lookup down |
| S2 (done) | Lineage fix, `wpk parent`, roll-up on the board, note senders, constraints in briefs | dispatch from a folder with no `$WPK_WPID`; adopt the covsight four |
| S3 (built) | Check-in notes and the check-in step; wake stopped requesters; tree budget | replay the covsight sequence with the fake model: two check-ins (a question, the wrap-up) |
| S4 | `signal`, `after`, `wait packet:` | a waiter wakes on a milestone; a failure or a missing packet wakes the parent; a cycle is refused |
| S5 | Real run: covsight phase 1 as a master packet | you only answer questions |
| S6a (done) | Dividing work (§8): the planning rule, job sizes in every prompt | see what pss-bench-up-setup does with it |
| S6b | Worktree children | a pilot |

S1 came first: it was small, and it closed a gap that was open.

## 7. Not checked

- Whether pushing a branch without a PR starts CI in the fork itself. Actions is enabled there. It would
  cost runner time but involve nobody upstream.
- Whether Codex sessions outside wpk are recognised by the `pre-push` hook (it looks for `CODEX_*` variables).

## 8. Dividing the work

Asked 2026-12-22: should pss-bench-up-setup have been divided? Read from its journal and step transcripts.

**What it did.** 99 runner steps, 23.8 hours of step time, about $116, one step at a time. It never
spawned a child or used a sub-agent.

**What it waited for.** 19.8 of the 23.8 hours (83%) were spent inside tool calls, mostly builds and simulations:

| | Hours |
|---|---|
| `dfm` (builds and grouped runs) | 8.6 |
| `run_cases.sh` | 9.5 |
| other shell commands, some of them simulations | 10.7 |

(The rows add up to more than 19.8 because calls overlap.) Its jobs have 2 cores and 6 GB, `c2`, on hosts with 32 and
28. Its own notes say "max 2 cores". Its `project.toml` has no `sizes`, so it was never told that larger jobs exist.
**More cores come before more agents here.** How much faster `c8` is has not been measured.

**What could have been divided.** By my reading of the milestones, not tested:

| Milestones | Divide? |
|---|---|
| M1-M5: bench, reference model, handshakes, linked lists | no: each builds on the last, in the same model files |
| M6: rings, pause, bus errors, pass-through, reset | partly: separate tests, but shared model and checker |
| M7: coverage groups, then tests for the gaps | yes, once the coverage structure was committed |
| M8: configurations B and C, the 31-channel one, five separate tests | yes, after phase 1 (the switch) is committed |

wpk could not have done this safely: children in one repo share one folder until worktree children exist
(`parallel-packets-research.md` P1, P2). It also never raises the question: `instruct-outline.md` says to work only on
the active item, and `instruct-plan-only.md` asks for an order, not for what depends on what.

**Built (S6a).** In `protocol.md`, "Working through a plan", and in the plan-only instruction:

- An item that needs others first says so (`- after: 3.2`); one without that could run beside its neighbours.
- One line at the top of the outline, `Limit: cores | order | owner`, checked again at each batch or phase.
- What to do about each:

  | Limited by | Use |
  |---|---|
  | cores | independent runs at once, and a larger job size |
  | order, with independent items | sub-agents for reading and contained changes; a request for another repo; larger pieces are named in the summary |
  | order, one thing on another | nothing: go on one step at a time |
  | the owner | ask everything open in one go |

- Divide only if at least two items take several steps each, touch different files, have their own check, and what
  they share is already committed.
- **Job sizes.** A project with one size is now told what its job has and which larger sizes exist. A step can ask
  for one with `sets: {sizes: [c2, c8]}`: your yes applies it.

**Not built (S6b):** children with their own worktree. Until then wpk cannot hand out larger pieces of one repo.

M8 phases 2 and 3 would be a good pilot for worktree children; the pilot is still open in
`parallel-packets-research.md`.

## 9. The packet that asks manages the work to its end

Asked 2026-12-23. **Built and installed 2026-12-23 (`df4dd20`).** No real packet has landed a repo change through it yet.

### What happened: fw-axi-dma and Zuspec synth

fw-axi-dma sent two requests for the same repo, zuspec-synth, to two new packets. Times are UTC, 2026-12-23.

| Time | What | Asked of the owner |
|---|---|---|
| 04:37 | zuspec-synth-put-hang starts, from main `3055307` | send it? |
| 05:51 | it is finished, and stops | push its branch? |
| 05:58 | zuspec-synth-joins starts, from the same `3055307`, without the first fix; fw-axi-dma goes to sleep | send it? |
| 06:36 | it is finished, and stops until 16:14 | push its branches? |
| 06:57 | fw-axi-dma has cloned both from their folders, merged them and tested the result | how to combine them? It recommended "I merge to main" |
| 16:14 | fw-axi-dma finds nothing merged, and stops again | have you merged? |
| 16:29 | told to do it itself if needed, its step does; the merges are on main 17 seconds after the answer | |

Six questions, four of them about carrying commits from one packet to another. The causes:

1. The protocol said "don't change that repo yourself", so work that could be done in line had to be sent out.
   fw-axi-dma has a writable clone of zuspec-synth, and for the second request it only waited.
2. Nobody owned the landing. The brief said what "done" is, not which branch the work is for or who merges it.
3. Each sub asked to push, although the parent could and did read its folder.
4. A parent could accept a sub's work only in a managed project with a funded gate. Both subs stayed on the board as yours to review.

### The rule

- **In line first**, when the dependency's source is a writable clone in the workspace and the packet would mostly wait.
- **Otherwise a request, managed by the packet that sent it.** The sub commits on its branch and stops. It does not push, and does
  not ask you to. The parent checks the work, merges it (several results together), checks again, pushes, and closes the sub, or
  sends it back.
- **You are asked once, when the request is sent.** `lands: [{repo, into}]` on that question shows what a yes allows. A later
  no takes it back. A question the task itself raises still comes to you.

### What wpk checks (`landing.py`, `upward.py`)

- `review: accept` is refused while the sub's commits are not on `origin/<into>`, or if you were never asked. A rebase or
  cherry-pick counts; several commits squashed into one do not, and then the parent has to ask.
- `resume: done` is refused while a request is out or its packet is not closed.
- The board shows finished work as the parent's for 24 hours, then as yours.
- Requests sent before this was installed hold nobody up, but their packets can be closed the same way.

**Not enforced:** in line or request, and where a step pushes, are instructions in `protocol.md`. The push guard (§5) still applies.
Packets made by `wpk start` (dispatch) keep their own delivery; this is for requests.

## 10. A request's packet is kept in the packet that asked

Asked 2026-12-23: a request should not add an unrelated packet to the boards. **Built and installed
2026-12-23 (`ce58c41`).** Tried once on the live server, with a small request that had no repo to merge.

- **Stored** in `<packet>/.wpk/subs/<name>/` (a packet without `.wpk/`: `<packet>/subs/<name>/`). Its registry entry says
  `within = "<the parent's root WPID>"`, so it is scheduled, logged and costed like any packet.
- **Names.** `to:` in a brief names a sub-packet of the one that asks: a new one, or one it has, which gets the brief as its next
  batch. If an unrelated packet has the name, that packet is left alone and the new one is called `<parent>-<name>`. Only the
  owner can send a request to another packet (`wpk request send --to NAME`) or give it a folder elsewhere (`--dir`).
- **Board.** It has no card. The parent's card lists it. When it needs you, the parent's card moves to Needs you and
  shows what it asks, and the question is in Home and in notifications under the sub's name. `/b/<board>?parent=<name>` still shows
  the family. If the parent is no longer registered, it gets a card of its own. `wpk ps` lists it under its parent.
- **Lifetime.** Marking the parent done closes its finished subs as done and drops the rest; dropping it drops them all.
  Closing it closes them, reopening it brings them back, and moving it to another board moves them. All are refused while a step
  runs in one. What is unsaved in a sub counts as unsaved in the parent: deleting the folder is refused, or keeps the commits in a bundle.
- **Git.** A sub's folder is inside the parent's clone, so its steps run with `GIT_CEILING_DIRECTORIES`, and git there never
  finds the parent's repo.

Not done: pausing the parent does not pause its subs (`wpk tree <packet> --hold` holds them all). Packets that requests made before this keep
their folder and card. Claude Code reads the `CLAUDE.md` of parent folders, so a sub's steps see the parent repo's too.

### Local development (`prompts/local-dev.md`)

wpk ships default rules for a workspace with an `ivpm.yaml`, and every step there gets them ahead of your notes, the board's and the
project's, which can overrule them. In short: a real directory in `packages/` is an editable clone, and the fix a packet waits for is made
there; a symlink is a shared copy and is never changed; branch before the first edit; commit there; land the dependency before the work
that needs it, moving its pin; `ivpm status` before finishing. They are instructions: nothing checks them, except that a close counts
unpushed commits in `packages/` as unsaved.
