# Managed projects: who else does this, what to learn, what is ours

Written 2026-12-22. Assesses `../managed-trees.md` and `../project-learning.md` before they were built. Since then the charter, funded gates, parent reviews and answers,
the packet record, and freeze and thaw have been built, along the lines of §5.
Marks: [D] the maker's own docs or post, [P] a paper, [M] measured here, [G] general knowledge, not looked up.
"Not found" means not found in the pages read, not that it does not exist.

## 1. Verdict

- **The direction holds. Few of the parts are new.** Paperclip already has goals above projects above tasks, a lifetime budget per
  project, and escalation up a chain of managers.
- **What I did not find anywhere** is the owner's decisions becoming approved rules that stay in the project's files, a trace from result
  back to decision, and a project that can be put away for months and checked before it resumes. Nor any of this on a compute farm.
- **One part of our design should change: earning trust by counting correct predictions** (§4). The first real data does not support it.

## 2. Who has what

| | Tree from goal to task | Budget | Questions go up first | Learns from the owner | Put away and resume | Farm |
|---|---|---|---|---|---|---|
| **Paperclip** [D] | yes: goal, project, issue, run | per agent and company monthly; per project a lifetime cap that pauses it | blockers go up `reports_to`; not stated for questions | keeps decisions as training examples to export; no reuse described | archive keeps everything; no check on return found | not found |
| **Gas Town** [D] | convoys of tasks | not found | yes: Deacon, Mayor, then you, by severity; repeats after 4 h | not found | pauses everything, not one project | not found |
| **Devin** [D] | coordinator and managed Devins | by organisation; limits per child session | children wake the coordinator | suggests knowledge from your feedback, you edit or dismiss; moving to skills on its platform | sessions, for 14 days | not found |
| **Factory Missions** [D] | plan, milestones, features; being replaced by "workstreams" | not found | you act as project manager | workers refine a skill library | pause | not found |
| **Cursor's research system** [D] | planners, sub-planners, workers | not found | no human once started | not found | not applicable | own machines |
| **Claude Code memory** [D, partly second-hand] | no | no | no | writes its own notes, in your home folder | no | no |
| **Synopsys agents** [D] | test plan to coverage closure | not mentioned | not mentioned | not mentioned | not mentioned | likely, not stated |
| **Ours, as designed** | yes, with the decision behind each packet | lifetime, released by gate | yes | approved rules in the project's files | freeze, then a thaw check | Slurm and LSF |

Our row is the design. What is built is in the two documents' status lines.

Older ideas we are borrowing [G]: stating intent and leaving the method to the subordinate (military "mission command"); limits of
authority by amount and type (every finance department); funding a project gate by gate; and precedent, where a ruling is cited until
overturned. They have been tested on people for a long time, which is a good sign.

## 3. What to learn

1. **A vague directive is multiplied.** Cursor: scale "amplifies everything, including suboptimal and unclear instructions". Agents also
   pulled in dependencies nobody had ruled out. [D] → The charter needs an "out of scope" and a "do not use" list.
2. **A single point that accepts all work becomes the bottleneck.** Cursor removed its integrator for this reason, and later its judge. [D]
   → Our parent should check a sub's evidence with tools, not re-review the work.
3. **Models are generous reviewers.** Anthropic: agents "skew positive when grading their own work", and a separate evaluator still leans that
   way until tuned to be sceptical. [D] A chip-design paper puts it as "different agents are not necessarily independent judges". [P] → Keep
   the gate evidence a command that passes or fails.
4. **Mostly serial beats broadly parallel.** Factory: "serial execution with targeted parallelization has worked better". Its median mission ran
   about 2 hours and the longest 16 days. [D] → Do not measure us by the number of subs. No one I found reports a project lasting months.
5. **Rule files help little, and cost.** In one study, model-written context files changed success by -0.5% and -2%, developer-written ones by about +2.4%, and
   cost rose over 20%. Neither differs significantly from no file; the two do differ from each other (p = 0.038). [P: Python bug fixes only]
   → Supports your approving every rule, and keeping them few. Test with and without. Leave out overviews.
6. **Agents obey stale rules.** One kept an obsolete design because a decision record called it mandatory. [D, anecdote] → Each rule needs its reason and a
   clause: "if this no longer fits, stop and propose a change". A replaced decision must say so.
7. **Link the work to the decision.** `dld-kit` (6 stars) puts a decision's id in a code comment and flags code that changed under it. [D] → A
   decision id in commit messages gives us most of that for nothing.
8. **Asking wears people out.** Papers here are simulations, or a single author labelling 125 actions, so weak evidence. [P] They agree on two
   points: a wrong silent answer costs far more than a needless question, and quick approvals are poor evidence.

## 4. What our own first data says

I recorded one tree's answers and had a model predict each from the question, the recommendation and earlier decisions. [M] The sample is
small: one tree, one owner.

- **Predictions were no better than always taking the recommendation.** A run of correct ones would have been reached at once, and would have
  proved nothing. It missed where the owner disagreed, which is what mattered.
- **No earlier decision settled a later question**, by the model's own account.
- **Agreement is inflated.** The board pre-selected the recommended choice and pre-filled the confirmations.
- **Many questions only asked permission to start a piece of work.** A charter with a funded gate removes most of those with no learning at all.

That is enough to stop a mechanism being built on the assumption that it would work.

## 5. What I would change

| Now | Change to |
|---|---|
| Trust earned by a run of correct predictions; ask / tell / decide | **A parent answers only when it can cite an approved rule or the charter.** Otherwise the question comes to you. No counting |
| How much a parent may decide depends on the kind of question | It depends on **how costly a wrong answer is and whether it can be undone** |
| Learning first, then the charter | **Charter and funded gates first.** They remove more questions, sooner |
| Recommendations pre-selected everywhere | Not pre-selected on real decisions in managed projects, so your answers mean something |
| Parent accepts or returns work | Parent accepts on evidence from a command; judgement calls wait for the gate |
| `decisions.md` entries stand alone | Each says if it was replaced, and by which; commits carry the id |

What stays: your answers recorded as you give them, rules only with your approval, everything in the project's own files, the packet record, freeze and thaw.

## 6. Where we are unique

**Not unique:** agents in a hierarchy, goals, budgets, escalation, memory. Claiming any of these alone would be wrong.

**Not found elsewhere:**

1. **The project owns what it has learned**, as reviewed plain files. Elsewhere it sits on the vendor's platform or in one user's home folder.
2. **Time.** Others run for hours to weeks. We are designing for months, with the budget stopping and starting, and a check before resuming.
3. **From result to reason.** Commit, packet, plan item, decision, your words.
4. **On the farm, with the tools and people silicon work needs**, where evidence is a simulation or a coverage number and not a model's opinion.

The first three are design choices that others could copy. Paperclip is nearest: it already keeps decisions and lifetime budgets, and lacks the farm.
The fourth is harder to copy. **Their combination on a real IP is the thing to prove**, and nobody I found has shown it. Synopsys has demonstrated test plan to
coverage closure, and said availability would be in the second half of 2026.

**The honest risk:** all of this helps only if projects really run for months under one directive. We have not shown that yet.

## 7. Suggested order

1. Record decisions. Leave predictions as a measuring tool, not a feature.
2. A charter and a lifetime envelope for one tree. Count the questions that disappear.
3. Rules, by hand at first: write the first few yourself with the planner, and see if a sub ever cites one.
4. Whole-tree hold and priority. Then the small IP.
5. Freeze, when a project actually needs it.

Watch: Paperclip gaining a Slurm or LSF adapter, or feeding stored decisions back to agents.

## 8. Sources

Paperclip: docs.paperclip.ing guides on goals, projects, costs, decisions, delegation, and reference/api/decision-training. Gas Town: github.com/gastownhall/gastown,
docs/design/escalation.md. Devin: docs.devin.ai, knowledge, advanced capabilities, release notes (first part only). Factory: factory.com/news/missions,
docs.factory.com/cli/features/missions. Cursor: cursor.com/blog/scaling-agents, /self-driving-codebases. Anthropic: /engineering/harness-design-long-running-apps.
Rule files: arXiv 2602.11988v3. Decision records: oreilly.com/radar/coding-agents-love-decision-records, github.com/jimutt/dld-kit. Asking people: arXiv 2605.19151,
2606.08919, 2604.08588, 2606.21399. Chip design: arXiv 2611.10025 (first third in full), 2606.19795 (roadmap section not read), Synopsys release of 2026-07-26.
