# Work packets and agent swarms

Status: sanity-check, 2026-12-22. Nothing here is built or decided. It builds on `../sub-packets.md` (packets that
check in, wait and message) and `../parallel-packets-research.md` (fan-out in one repo), and adds sources newer
than theirs. [V] = quote or number checked in the source text; [A] = read by a sub-agent, not re-checked.

## 1. Verdict

- **Orthogonal in purpose.** A swarm answers "how do N agents finish one goal quickly?" A packet answers "how does
  one piece of work survive many actors, human and agent, over days or weeks?" A swarm can run *inside* a step.
- **Not orthogonal once packets coordinate.** Dispatch, check-in, `after` and `tell` are a coordination layer, and
  the swarm results apply to it directly.
- **Swarms are moving toward durable work records**, so the gap is narrowing from their side.

## 2. Compare and contrast

| | Agent swarm | Work packets |
|---|---|---|
| Goal | Throughput on one goal | Continuity and accountability across many pieces of work |
| What persists | The repo, plus some shared docs or an issue ledger | Folder, memento, journal, status, artifacts, cost |
| Actors | Agents; the human starts it and judges the result | Humans, interactive agents and the runner take turns |
| Lifetime | Usually minutes to hours | Days to months, across sessions and projects |
| Workspace | Usually one shared codebase | One folder or repo per packet |
| Coordination | Planner tree, shared state, sometimes messages | Hand-offs, requests, waits; owner approves cross-project work |
| Main failures | Collisions, duplicated work, conflicting decisions | Lost hand-offs, unread results, stale "next action" |

The failure rows differ, which is the best evidence that these are different problems. The covsight run
(`../sub-packets.md` §1) failed in the packet way: results arrived and nobody read them.

## 3. What swarms have learned

1. **Shared state does most of the work; direct messages add little.** In OpenTeam, 8 agents passed 37.0% of tests
   with everything on, 36.0% with only direct messages off, and 31.3% with all coordination beyond the repo off [V].
2. **Agents send early and read late.** With two agents in one repo, about a third of messages were never read and
   only 21-23% were read before the recipient's first edit. Messaging raised cost [V].
3. **Order beats conversation.** In the same study one A-then-B hand-off raised joint success from 16% to 54% on
   conflicting requirements, at 1.17-1.18x the single-agent oracle's token cost [V].
4. **Hand-offs fail by omission.** Takeover completion fell from 100% to 45.6% when the first agent left out
   constraints only it knew [V]. Tone made no consistent difference [V].
5. **No two planners may decide the same question.** Cursor's fixes were planners owning their decisions, shared design docs
   that code refers to, and a neutral agent for merge conflicts. Conflicts went from over 70,000 in under two hours to
   under 1,000 in four [A; vendor's own numbers].
6. **Independent reviewers add up.** Cursor: "No single lens catches everything, but decorrelated lenses stack" [A].
7. **Cheap watchers, expensive judgement.** Yegge, after retiring Gas Town: "crons watch, models act" [A]. He kept
   the durable work ledger (Beads), hand-offs, mail and a merge queue, and gave up on reusable harnesses [A].

**Limits of this evidence.** Items 1-4 are preprints on short tasks. Item 1's ablation is one task and one model
family; items 2-4 use two agents. None tested long-lived work across repos, so they give direction, not numbers.

## 4. Should packets message and schedule each other?

**Schedule: yes, by declaring conditions.** A packet says what it waits for and `wpkd` decides when it is due. This is
S4's `signal`, `after` and `wait packet:`. A packet should not be able to start a peer directly; that would bypass
priority, budget, presence and the owner.

**Message: yes, but last and narrow.** `tell` should inform, never assign, as `sub-packets.md` §4 already says.

| Need | Mechanism | State |
|---|---|---|
| "Start me when X is released" | `after`, `wait packet:X@released` | proposed (S4) |
| "Here is my result" | check-in to the parent | proposed (S3) |
| "Please do this work" | request, owner-approved | built |
| "You should know this" | `tell`, copied to the parent | proposed (S4) |
| "We both need this fact" | board notes or a contract file, not a message | board notes built |

## 5. Problems found in the current code

1. **Every mailbox note speaks with the owner's authority.** `notes.section` puts all notes under "Notes from the
   owner" and says they take precedence over the instruction; `ctxhook.NOTE` and `protocol.md` say the same. Request
   results use this path today, so another agent's report text arrives as an owner order. The `by` name is shown, but
   the framing contradicts it. `tell` would let any packet redirect any other. Notes need a sender kind (owner,
   parent, peer, result), and only the owner's should override.
2. **A missing target counts as finished.** `waiting._done` returns True when the packet waited on is gone, and any
   stop (failed, paused, asking) satisfies a wait. That suits children. `wait packet:X@released` must not inherit it.
3. **Request briefs have no place for constraints.** The sections in `../delegation.md` §2 are Background, Task,
   Reproduce, Done when and Meanwhile. Given §3 item 4, add "Constraints and decisions already made".

## 6. Suggested changes to the sub-packets plan

| Order | What | Why |
|---|---|---|
| S1, S2 | unchanged | |
| new, before S3 | sender kind on notes | S3 sends more agent-written text down this path |
| S3 | check-in; also a constraints section in briefs and check-in notes | fixes the failure that actually happened |
| S4a | `signal`, `after`, `wait packet:` | strongest evidence |
| S5 | covsight phase 1, without `tell` | shows whether messages are missed |
| S4b | `tell`, only if S5 shows a case the table in §4 does not cover | weakest evidence |

**Do not copy:** open peer-to-peer chat, standing role agents (Mayor, Witness), a shared workspace across packets, or
a race for agent count.

## 7. What would change the verdict

- Claude Code agent teams become durable. Today they are experimental, one per session, and the team's config is
  removed when the lead exits normally [A].
- A swarm ledger (Beads, Gas City) gains workspaces, artifacts and human turns.
- Most packets turn out to be short, agent-only and in one repo. Then a swarm would serve better.

## 8. Sources

- OpenTeam, "Scaling Up While Scaling Down": https://arxiv.org/abs/2612.31619
- "Decentralized Multi-Agent Coordination and Communication in Shared Codebases": https://arxiv.org/abs/2611.00314
- "Mighty Models, Terrible Teammates": https://arxiv.org/abs/2612.01514
- Cursor, "Agent swarms and the new model economics", 2026-07-20: https://cursor.com/blog/agent-swarm-model-economics
- Yegge, "The Shape of Things to Come", August 2026: https://yegge.ai/essays/the-shape-of-things-to-come/
- Gas Town, marked retired: https://yegge.ai/gastown
- Claude Code agent teams: https://code.claude.com/docs/en/agent-teams
