# Research: packets that fan out into parallel sub-packets

Status: **research and proposal, nothing built** (2026-11-18). Decisions 1-5 accepted; the pilot project is still open. Next: P1.

## The question

The packet-and-steps model works for one long sequential chain: each step is a fresh session that reads a
memento, does a bounded piece, and commits. Can the same model scale *out*? The target cases are very
large tasks whose pieces are interchangeable, such as building a full design IP or writing and validating
100 simulation tests. Tokens are effectively unlimited, and steps run on SLURM/LSF through the existing
scheduler. The pieces are too long for one in-step sub-agent, so each needs its own chain of steps.

Scope set by the owner:

- Sub-packets work on the root project only, never on dependencies (`packages/`).
- Each sub-packet works in a git worktree of the parent's tree. When `ivpm.yaml` exists, the runner runs
  `ivpm update` there. ivpm knows about worktrees: it points `packages/python` at the worktree's source and
  symlinks dependencies whose specs match the root tree. work-packet itself knows nothing about `packages/`.
- Finished work merges back into the parent.

## What work-packet has today

Children already exist, but they are lightweight: they get no workspace, and nothing merges their work back.

| Piece | State | Where |
|---|---|---|
| A step spawns children via memento `spawn:` (`name`, `instruction`, `copy`, `model`); idempotent WPIDs; no count limit | built | `spawn.py`, `schema.py:468`, `protocol.md:138` |
| Children live as siblings in the project's `runs/`, with a `parent` link | built | `spawn.create_children` |
| `resume: wait children / any children / a, b`; a stopped child wakes its parent | built | `waiting.py`, `executor._wake_parent` |
| The parent's prompt shows a `## Children` table: state, step, first line of the last summary | built | `prompt.py:28` |
| `wpk report` rolls children's reports up recursively | built (owner-facing, not in the prompt) | `report.py:221` |
| **Workspace per child** | **missing**: `workspace.prepare` runs only for the root; a child's cwd is its run dir | `executor.py:840, 913` |
| Worktree + base + branch + merge-with-abort + diff | built for *splits* (one human-landed copy, a separate project, git only, max 99) | `split.py` |
| One job per step, `wpk step <abs path>` on local/SLURM/LSF; concurrent packets per project allowed | built; `max_concurrent` defaults to 1; shared filesystem assumed | `sched/` |
| Per-pool / project / packet budgets | built; nothing per parent or subtree, no `max_children` / `max_depth` | `sched/budget.py`, `dispatcher._caps` |

Earlier designs already point this way, but none of them is built:

- `run-binding-v1.md` R7: sibling worktrees `../<name>@<child>/`, each a full packet.
- `packet-shapes.md:442-498`: child result refs, the parent integrates in spawn order with a mechanical
  `integrate`, a conflict becomes a parent model step, the check runs after each merge, and plain folders use
  a shadow repo.
- `long-running.md` §10.2: "Children with workspaces … merging back is the parent's step".
- `packet-card.md:839`: `max_depth`, `max_open`, nested budgets.

## What others found

Sources and full notes are in the appendix. The lessons that are well sourced:

1. **Hierarchy, not a swarm.** A planner splits the work, workers never coordinate with each other, and a
   judge or verifier gates progress. Cursor (hundreds of agents over weeks), Cognition (2026), and Google/MIT
   scaling work all agree. In the Google/MIT work, independent agents amplified errors 17x, against 4x with a
   central orchestrator. MAST traced about 37% of multi-agent failures to misalignment between agents.
2. **Write sets that don't overlap.** Two agents changing the same files cause most conflicts, and Cognition's
   "implicit decisions" problem: siblings make choices that don't fit together.
3. **Lock files and a single integrator agent both became bottlenecks.** Cursor dropped both. Workers rebased
   onto trunk and fixed their own conflicts, with the test gate deciding. Anthropic's 16-agent C compiler did
   the same.
4. **One failing target makes N agents fix the same bug.** The compiler team broke "compile Linux" into
   independent failures using an oracle: GCC compiled most files. In hardware, a reference model or golden sim
   can play that role.
5. **A strict test gate on every merge.** Regressions grew with parallelism. Workers need a fast, sampled test
   mode and short test output.
6. **A reviewer with a clean context before each merge.** Cognition found about 2 bugs per PR this way.
7. **Fresh-context cycles counter drift.** Cursor's judge cycles are the same idea as our steps.
8. **Hardware generation works best spec-first and hierarchical.** Examples: ChipCraftBrain's 4-8
   dependency-ordered submodules with synchronised ports, and UCAgent's staged verification flow with a checker
   per stage.
9. **Unsolved everywhere:** how a worker passes a discovery that should change its siblings' work back to the
   planner.

## How this maps onto packets

The packet model already fits most of these lessons:

- Fresh-context steps play the role of Cursor's cycles.
- The root packet is the planner and judge.
- Mementos are the "progress files" the compiler team kept.
- `wait children` plus a parent wake is fan-in.

What's missing is the worker's own tree and the way work comes back. The proposed shape:

**1. Contract first, then fan out (parent steps).**
- Before spawning, the parent commits what the children all depend on: interfaces, port lists and register
  map, the testbench environment and coverage plan, conventions, and a fast test command.
- After that, each child owns a disjoint set of files, stated in its spawn entry (`owns: [globs]`).
- This is protocol guidance plus one new spawn field. It enforces the single-writer rule for shared decisions.

**2. Worktree children (runner).**
- `spawn:` entries get `worktree: true`. The decision records `base`, the parent folder's `HEAD` at commit.
- The runner creates `<folder>/.work-packet/trees/<child>/` on branch `wpk/<root-name>/<child>`, then runs
  `ivpm update` when `ivpm.yaml` exists. This replaces R7's sibling `../<name>@<child>/` (owner's choice,
  2026-11-18): everything stays under the packet folder, and archiving or removing the packet takes its trees
  with it. See "Trees inside the packet folder" below.
- The child's steps run with that tree as cwd, through the normal scheduler. A child is a full packet: its
  own step chain, journal, attempts, usage-limit handling and asks.
- Requires a git parent folder. A plain-folder parent can't use `worktree: true` in v1; the shadow-repo idea
  in `packet-shapes.md` is the later path.
- Children may spawn children (sub-planners), with a `max_depth`.

**3. A merge queue in which the child lands itself (runner + child).**
- When a child completes, the runner tries to merge its branch into the parent's integration point, one child
  at a time, and runs the project's gate (`check` command) afterwards.
- Clean and green: the merge is recorded and the worktree removed. The branch is kept as a ref
  (`refs/packets/<root>/<child>`) for history.
- Conflict or red gate: the merge is aborted and the *child* gets one more step: "rebase onto <head> and make
  the gate pass". The child has the context; the parent doesn't. Following Cursor and the compiler team, there
  is no integrator agent.
- After K failed tries the child goes to NEEDS_INPUT, or escalates to the parent (point 5).
- Optionally, the child's last step is a review done by a fresh session against its diff. Steps already are
  fresh sessions, so that costs only a protocol rule.

**4. Fan-in that scales (prompt + board).**
- A child's last memento gets a short structured result: outcome, deliverables, a one-paragraph summary, and
  notes for the parent.
- With more than about 20 children, the parent's prompt shows counts by state plus only the rows that changed
  since it last looked, and points to a full `state/children.md` table, instead of 100 rows.
- The board gets an aggregate view of the children: progress, the merge queue, and failed or limited children.

**5. Escalation to the parent (later).**
- A child that finds the contract wrong raises an `ask:` addressed to the parent agent rather than the owner.
- The parent wakes, re-plans, and can amend the contract and post notes to its siblings.
- The owner still sees these questions on the board. That fits "questions are alignment": the parent is the
  first reader, not the only one.

**6. Scale controls (scheduler).**
- Per parent: `max_children_running`, `max_depth`, and a subtree budget, plus a raised `max_concurrent`
  for the pool.
- The SLURM/LSF backends already submit one job per step. Job arrays aren't needed for v1.
- `scheduler.due` and `waiting` load every child's status on each pass. That is acceptable for hundreds of
  children; at thousands it needs an index.

## Trees inside the packet folder

Checked with git on a scratch repo (2026-11-18): `git worktree add -b c1 .work-packet/trees/c1` inside the
main tree works.

- Packet folders already list `.work-packet` in `.git/info/exclude` (`project.py:263`). That file lives in the
  shared git dir, so every worktree of the repo honours it too.
- With the exclude in place, `git status` stays clean and `git clean -fdx` skips the nested repository.
  `git clean -ffdx` (double `f`) would delete it, as it would anywhere.
- Without the exclude, `git add -A` adds the tree as an embedded repository (a gitlink). The runner should
  check that the exclude is present before it creates a tree.
- Moving the packet folder breaks the worktree links, as it would for siblings. `git worktree repair` fixes
  them, and so do relative worktree paths (git 2.48+, unverified here).
- Tools that walk the folder without honouring git ignores can find each child's files: FuseSoC core
  discovery, CMake `GLOB_RECURSE`, `find` and `grep -r`. pytest (default `norecursedirs` includes `.*`) and
  ripgrep/Claude Grep (hidden directories, `info/exclude`) skip them. Worth checking per project.
- The parent's agent has the folder in `--add-dir`, so it can see and edit the children's trees. The protocol
  says to leave them alone; the merge check can confirm that the parent's own commits don't touch them.
- To confirm with ivpm: that it treats `.work-packet/trees/<child>` as a worktree of the root even though the
  main repo is a parent folder of it.

## Risks and open questions

- **Children must not change dependencies.** ivpm may symlink a child's `packages/<x>` to the root tree's
  copy, so a child that edits it changes the root's dependency. work-packet won't know about `packages/`, so
  the guard is protocol text plus the merge check, which sees only the root repo. Is that enough, or should
  ivpm offer a read-only or copy mode for worktrees?
- **Merge target.** Merging into the parent's own folder while the parent may be running (or the owner is
  editing) breaks the single-writer rule. The alternative is an integration worktree `.work-packet/trees/@integrate`
  that the parent fast-forwards into its folder at the start of each step. Recommendation: merge only when
  the parent is not running (hold its lease), and use the integration worktree when the owner is present.
- **The gate's cost.** A full regression after every one of 100 merges is expensive. Options: run a fast gate
  per merge plus the full suite every N merges, or batch merges.
- **Shared filesystem.** v1 assumes it, as everything does today (`distributed.md`).
- **Is it worth it?** It is clearly worth it for interchangeable items: tests, independent blocks, slices of
  a migration. It isn't for a tightly coupled debug chain like pssc-debug, which would stay sequential, and
  the protocol should say so.

## Decisions

Accepted by the owner, 2026-11-18:

1. **Merge style:** a merge queue where the child lands itself. On a conflict or a red gate, the child gets a
   "rebase and fix" step. There is no integrator agent.
2. **Merge target:** the parent's folder, merged only while the runner holds the parent's lease (the parent
   is not running). When the owner is present on the folder, merges go to `.work-packet/trees/@integrate`
   instead, and the parent fast-forwards at its next step start.
3. **Plain-folder parents:** refuse `worktree: true` in v1. The shadow repo comes later.
4. **`owns:` globs:** advisory in v1 (my default; I had not made a recommendation when the owner agreed, so this one is open to change). The merge report lists files a child changed outside its globs and
   passes that list to the parent, but it does not block the merge. The reason: fungible work often has to
   touch a shared registry, such as a test list or a Makefile. Blocking can come later if drift shows up.
5. **Child trees:** in `.work-packet/trees/<child>`.

Still open: **the pilot task and project**, for example "N cocotb tests from a coverage plan".

## Possible phases (not started)

| Phase | What | Check |
|---|---|---|
| P1 | `spawn: worktree: true`, base/branch record, `ivpm update`, child cwd = worktree | 3 fake-model children each commit on their own branch; parent folder untouched |
| P2 | merge queue + gate + child "rebase and fix" step; result ref; worktree cleanup | two children conflict; the second fixes itself and lands; a red gate is never merged |
| P3 | structured child result; scaled `## Children` view; board aggregate | 100 fake children; prompt stays small; board shows counts and the queue |
| P4 | `max_children_running`, `max_depth`, subtree budget | fan-out of 100 with a cap of 10 never runs more than 10 |
| P5 | protocol: contract-first, `owns:`, when not to fan out; review step | pilot on a real project |
| P6 | escalation to the parent | a child's contract question wakes the parent, which amends the contract and notes siblings |

## Appendix: sources

- Anthropic, building a C compiler with parallel Claudes: https://www.anthropic.com/engineering/building-c-compiler
- Anthropic, multi-agent research system: https://www.anthropic.com/engineering/multi-agent-research-system
- Cursor, scaling long-running autonomous coding: https://cursor.com/blog/scaling-agents
- Cognition, Don't Build Multi-Agents: https://cognition.com/blog/dont-build-multi-agents and the follow-up
  https://cognition.com/blog/multi-agents-working
- Claude Code agent teams: https://code.claude.com/docs/en/agent-teams
- Towards a Science of Scaling Agent Systems: https://arxiv.org/abs/2512.08296
- MAST, Why Do Multi-Agent LLM Systems Fail?: https://arxiv.org/abs/2503.13657
- ChipCraftBrain: https://arxiv.org/abs/2604.19856; VeriGraphi: https://arxiv.org/html/2604.14550v1;
  UCAgent: https://arxiv.org/abs/2603.25768; LocalV: https://arxiv.org/html/2602.00704v1
- HTCondor DAGMan rescue DAGs: https://htcondor.readthedocs.io/en/latest/automated-workflows/dagman-completion.html;
  Snakemake: https://snakemake.readthedocs.io/

The web research covered these sources directly. It did not check Copilot coding agent, OpenHands,
SWE-agent, Factory or Amp individually.
