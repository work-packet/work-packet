# How a project learns, and how its packets are traced

Status: **built, 2026-12-22:** the records (L0), the envelope (L0b), `packets.toml` and `wpk tree` (L1), approved rules in every step's prompt
(part of L2), and parents answering from the charter or a rule (L3). Next: drafting rules from answers (the rest of L2).
Companion to `managed-trees.md` (a **tree** is a top packet and all its sub-packets).

**The learning is part of the project.** So it lives in the project's own files, not in wpk's
home, a board or a model's memory. It moves, freezes, thaws and gets reviewed with the project.

## 1. Where we were

| Today | Problem |
|---|---|
| Your answers are in each packet's `journal.jsonl` | nobody reads them again, and a sibling packet never sees them |
| `learn.py` groups notes and answers with similar words and offers each group as a rule | few are worth keeping. Most are hand-off instructions that happen to share words, not rules |
| A kept rule goes to `agent.md` in one packet's `.wpk/` | no packet has that file; it would not reach the rest of the tree |
| `.wpk/` is excluded from git | a clone does not have it, and it goes when the packet's folder is deleted |
| Board notes (`boards/<name>.md`) reach every packet on the board | useful, but they live in wpk's home and are written by hand |
| `[origin] parent` links a sub to its parent | the history store's `edge` table is filled only from children inside one packet, so once a sub is closed the link is not in history |

The lesson from `learn.py`: a rule cannot be recovered later from the words. It has to be caught **when you answer**, while the
question, the reason and the alternatives are at hand.

## 2. Where it lives

The top packet's folder: its `AGENTS.md`, and a `docs/dev/` folder for the rest. Plain files, readable without wpk; in git if that folder is a repo.

| File | Holds | Who writes it |
|---|---|---|
| `docs/dev/charter.md` | goal, gates, budget, decision rights | you and the top packet, agreed |
| `docs/dev/decisions.md` | every answer, in order; never edited, only replaced by a later entry | wpk, at the moment of the answer |
| `AGENTS.md` (in the folder's root), section "Learned" | the short list of rules in force, each citing its decisions | the top packet proposes, you approve |
| `docs/dev/packets.toml` | every packet the project ever had (§6) | wpk |

`docs/dev/` and not `project/`: "project" already means a packet in wpk. If the folder's `docs/` is published as a site, leave
`docs/dev/` out of the build.

**Keep these files out of the product repos.** A product repo may be public, and a planner's folder may be a checkout of one. Your
decisions and reasons should not be published by an ordinary `git add`. A managed project's top packet should get a
folder of its own (`wpk set <packet> managed=/full/path`), with a private repo if you want one.

What belongs elsewhere:

- **Facts about one repo** ("run the tests this way") go in that repo's own `AGENTS.md`, where anyone working there finds them.
- **Your general preferences** stay in your own notes. They are about you, not the project.

### Is it as simple as `AGENTS.md`?

For the rules, yes: a standard file that people and agents already know, instead of one wpk invents. Three things it does not do alone:

1. **It does not reach the tree.** Packet folders do not nest, so a sub in another folder never sees the top packet's file.
   Runner steps also start Claude with `--setting-sources ""`, and wpk never mentions `AGENTS.md`, so today a step sees one only if
   it happens to open it. wpk must put the "Learned" section of the top packet's file in every step's prompt, and point to the repo's own.
2. **It should not hold the history.** Every step pays to read it. Questions, reasons, replaced answers and hit rates go in
   `decisions.md`, which is read only when needed.
3. **It does not say when to involve you.** That needs the record in §5.

So: `AGENTS.md` is what the project knows, `decisions.md` is why, and `packets.toml` is what was done about it.

## 3. What is recorded

A decision:

```markdown
### D-007  2027-02-03  release                       by: owner
Q: May a release go out while one check is switched off?
A: no        (recommended: yes)
Why: nobody will remember to switch it on again
Applies to: project        Asked by: parser-planning step 9
```

A rule, made from it:

```markdown
- **R-004** Never release with a check switched off. (D-007; release)
```

- **Kind** (`release` here) comes from a short list the project keeps, about ten: naming, interfaces, dependencies, test
  scope, release, and so on. It lets similar answers be compared.
- **Applies to:** `this question` or `project`. One extra click when you answer; the default is `this question`.
- **By:** `owner`, or `parent` citing the rule it used. A parent's own answers are recorded, but never count as evidence for a
  rule. Otherwise the project would teach itself its own guesses.

## 3a. What we collect, so the approach can be tuned

`docs/dev/data/` in the project's folder. **Raw facts, not averages:** a question we think of in March can then be asked of December's work.
They are copied from the packets' own records after each answer, when a sub-packet stops, and before a packet is closed, so they outlive its folder.

| File | One line per |
|---|---|
| `steps.jsonl` | runner step: cost, tokens, time, model, failed or not |
| `events.jsonl` | start, stop, hand-off, request and session; and each version of the charter and `AGENTS.md` |
| `answers.jsonl` | question put to you, answered or left blank: when asked and answered, where, whether it was pre-filled, whether it asked to start work |

| To tune | We look at | If it goes wrong, change |
|---|---|---|
| Is the charter doing its job? | questions per $100, and how many ask to start work, before and after it | what it says; the size of a gate |
| Are gate budgets realistic? | spent against budget at each gate | how the planner estimates |
| Are you the bottleneck? | hours from each stop to your next act | what the parent may accept; fewer, larger gates |
| Is the planner worth its cost? | its share of the tree's spend | how often it checks in; how finely it splits |
| Is work accepted too easily? | packets sent back after "done"; failures found after a gate | the evidence a gate asks for |
| Do rules help? | steps and cost before and after a rule; times it is cited; repeated questions | drop it |
| Do your answers mean something? | how often you differ, on questions that were not pre-filled | how questions are asked |

**Rules for using it:** change one thing at a time and note it in the charter, since its versions are recorded. Look at each gate, not each day. One tree is
one example; do not tune on it alone. Data describes what happened, and never grants a right.

**Not collected yet:** cost of your own sessions (their ids are kept, so it can be joined from wpk's token ledger while that lasts), core-hours,
and defects found later, which need a place to be said.

## 4. The loop

1. **Ask.** A sub has a question. The parent looks for a rule or decision that settles it.
2. **Settle.** If one does, the parent answers and cites it. If not, the question comes to you.
3. **Record.** wpk writes the decision. No model is involved, so nothing is lost or reworded.
4. **Generalise.** The top packet's next step is shown each new decision of yours, once, and asks: does this change a rule, add
   one, or contradict one? It drafts the change (`rules:` in its memento) and carries on.
5. **Approve.** Drafts come with the next questions the top packet asks you, and are on the Tree page and in `wpk rules` at any
   time. A draft that is not approved is not used.
6. **Use.** Rules in force go in the prompt of every step in the tree, beside the board notes. Decisions do not; a step looks
   them up when it needs one.
7. **Correct.** When you overturn an answer, the rule behind it is suspended and the packets that relied on it are told.

An answer that **differs** from the recommendation is worth the most. The parent must say what it had missed, not just note the new answer.

### Drafted rules (built 2026-12-23)

`rules.py`; the log is `docs/dev/rules.jsonl`.

- **What a new rule must rest on:** two of your decisions, or one you marked "holds for the whole project" on the answer form
  (`wpk answer -p ID`). wpk refuses the draft otherwise. A parent's own answers never count, or the project would teach itself its
  guesses.
- **Your answer:** yes, no, or `rule: ...` with your own words. "Take the recommendations" never adopts a rule, and a blank one
  is asked again next time. A draft you turned down is not offered again in the same words.
- **In the file:** `- **R-004** the rule. (D-007, D-012)`. Lines you write yourself are read by every step too, but only numbered
  ones can be changed by a draft or suspended.
- **Suspended:** overturning a decision suspends the rules that rest on it. Steps stop reading them, and the top packet is asked to
  draft a change or retire them.
- **`learn.py`** no longer makes proposals from packets in a managed project. Other projects keep it.

**Only the top packet writes the project's rules.** Subs propose in their reports. One writer avoids conflicting rules.

## 5. When to involve you

The first draft let a parent earn trust by predicting the owner's answers. Tried on real answers, predictions did no better than taking the
recommendation, and missed where the owner disagreed (`positioning/managed-projects-assessment.md` §4).

- **A parent answers only when the charter or an approved rule settles the question, and it cites the line.** Otherwise it comes to you.
- **What it may never answer** depends on how costly a wrong answer is and whether it can be undone. The charter lists these.
- **Your overturning an answer** suspends the rule behind it and tells the packets that relied on it.
- **On the board, real decisions in a managed project start blank.** Confirmations are still filled in, and recorded as such.
- `wpk decisions <packet> --predict` stays as a measuring tool. It decides nothing.

## 6. Tracing the tree

`packets.toml` gets an entry when a packet is made, and its outcome when it stops. It stays after the packet is closed or deleted:

```toml
[[packet]]
name = "parser-viewer"
wpid = "0b5f7c1e-..."
parent = "9d2a4e60-..."
item = "..."             # the plan item it was made for
because = ["D-009"]      # the decision that allowed it
outcome = "parser 0.5.0 released"
```

That is enough to follow the chain both ways:

- **Down:** goal → gate → plan item → packet → commits and release, with cost at each level.
- **Up:** "why does this code behave like this?" → commit → packet → plan item → decision → your answer and reason.
- **Across:** "I changed my mind on D-007: what depends on it?" → rules, packets, releases.

Seen as `wpk tree <project>` and a tree page on the board. Requests to other projects show as links, not as members. The
files are the record; the history store's `edge` table is filled from them and can be rebuilt.

## 7. Keeping it small and true

- **Limit the "Learned" section to about 30 rules or 4 KB** (wpk already cuts such notes at 4,096 characters). Every step pays to read it. Past the
  limit, the parent must merge or retire before it adds.
- **Rules expire.** Each is checked at a gate and on thaw: still true, still used? Unused through two gates means a proposal to retire.
- **Rules are advice; permissions are not.** Nothing in `AGENTS.md` can grant push, release, spending or access. Those stay in
  the charter and board notes, so an agent cannot widen its own rights by "learning" them.
- **Other projects learn nothing automatically.** A new project can start from another's rules, as proposals that name their source.

### Order of work

| | What | Check |
|---|---|---|
| L0 (built) | `decisions.md` and `data/` kept up to date; kinds; blank decisions | an old tree's answers and steps filled in |
| L0b | The charter's gates and envelope enforced (T2 of `managed-trees.md`) | work stops at the envelope; fewer questions ask to start work |
| L1 | `packets.toml`, `wpk tree`, links kept after closing | rebuild a tree, close a sub, and it is still there |
| L2 (built) | "Applies to" on the answer form; drafted rules; approval; the top packet's "Learned" section in every step's prompt. `learn.py`'s proposals off for managed projects | the same question is not asked twice in one tree |
| L3 (built) | Parents answer what the charter or a rule settles (T4) | overturned answers stay rare |
| L4 | Expiry, starting from another project | |

**The main test:** questions per $100 should fall while overturned answers stay flat. If both move, the project has only stopped asking.
