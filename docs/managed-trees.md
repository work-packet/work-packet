# Managed trees: from feature campaigns to whole projects

Status: **built, 2026-12-22: the charter in the prompts (§4), reviews and answers by the parent (§5), the envelope (§6), hold, freeze and thaw (§7).** Not built: combining several subs' questions into one, a class or core share for a whole tree, dividing the envelope, removing rebuildable files on freeze, T5. Compared with similar systems in `positioning/managed-projects-assessment.md`.
Builds on `sub-packets.md` (parents, check-ins), `scheduler.md` (classes, budget) and `delegation.md` (requests).
How a project keeps your decisions and learns from them, and how the tree is traced: `project-learning.md`.

## 1. The aim

Give one packet a large directive, such as "design and verify this IP". It breaks the work down, hands it out,
and runs as far as its budget allows. Several such trees share the farm by priority. One can be set aside for
months and picked up again. You see decisions at your level, not every question below it.

A **tree** here is a top packet and all its sub-packets.

## 2. Where we are

One planner with a handful of sub-packets works: it plans, sends work out, checks what comes back, and goes on. Looking at how
such trees and ordinary packets ran showed four things:

- **The shortage is the owner's attention, not agents or cores.** Far more packets wait for a review than are running.
- **Owners do not always agree with the recommendation.** On questions marked as real decisions they change a fair share of
  the answers, so a parent must not simply take what was recommended. Agreement on a pre-filled form means little.
- **The scheduler's ledger reads runner steps only.** The owner's own sessions can cost as much again.
- **Dormant work is not free.** It holds disk.

## 3. What stopped this scaling

Before the parts marked **Built** below.

1. **Questions do not go up.** `checkin.py` tells the parent to leave a sub's question to you. With 30 subs, you get
   the questions of 30 subs.
2. **Finished work does not go up either.** Every completed sub waits for your review on its own.
3. **Priority stops at the packet.** `classes.effective` never looks at the parent, so raising or lowering a tree means
   doing it to every member.
4. **Bigger trees get a bigger share.** `queue.order` shares cores per project, and each sub is a project. A tree with
   8 runnable subs gets up to 8 shares against a single packet's one.
5. **`low` does not mean "back burner".** Waiting work moves up a class every 4 hours, as far as `high`. That is right for
   fairness and wrong for something you set aside.
6. **The tree budget is a tripwire, not a budget.** `checkin_budget_usd` ($50) restarts each time you act on the parent, is
   checked only before a check-in or a send, and does not stop running subs. There is no lifetime figure to add to.
7. **Hold is per project.** Setting a tree aside takes one action per member.

## 4. The charter: what you hand the top packet

One page in the top packet, agreed before anything is dispatched. Everything else in this design refers to it.

- **Goal, and done when:** evidence, not activity ("all V2 rows closed at these seeds", not "tests written").
- **Fixed:** interfaces, spec version, tools, coding rules, what must not change.
- **Gates:** the points where you look. For an IP: spec and verification plan, first end-to-end test, V1, V2, V3, release.
- **Budget:** a total, released gate by gate (§6).
- **Decision rights:** what the parent may decide, and what always comes to you (§5).

**Plan only the next gate in detail.** Later gates stay as one line and a rough cost. A full breakdown of an IP on day
one would be wrong by the second week, and every sub would carry the error.

**Keep design and verification apart.** They get separate subs that share the spec and nothing else. If the
verification sub learns the intent from the RTL, it verifies the bug. A spec ambiguity goes to their common parent.

Two levels under the top (`max_depth = 2`, today's limit) are enough: IP, then workstream, then task. Each level
summarises, and each summary loses detail, so I would not go deeper until a real tree needs it.

## 5. Questions and reviews go up

A sub's question goes to its parent first. The parent does one of three things:

| | When | What you see |
|---|---|---|
| **Answers** | the charter, or an earlier answer of yours, settles it, and it can say which line | an entry in the decision log |
| **Combines** | several subs are asking the same underlying thing | one question, in terms of the goal |
| **Passes up** | anything else | the question, with the parent's view added |

Rules that keep this honest:

- **Always yours**, whatever weight the asker gave it: push, merge or release beyond a standing grant; more budget;
  a change to the goal, a gate or an interface; dropping or waiving a check; anything hard to undo. wpk enforces this from
  the question's fields where it can (`grants`, `sets`, `plan`, `request`); the rest is an instruction to the parent.
- **"It was recommended" is not a reason.** The parent must cite the charter or an answer.
- **A decision log per tree:** question, answer, the line it rests on, what now depends on it. You can overturn an entry;
  that sends a note to the subs it touched. Format and home: `project-learning.md`. Overturned entries are the measure of whether to widen or narrow the rights.
- **No silent stall.** A question the parent has not dealt with in a set time comes to you.

Reviews work the same way. The parent runs a sub's "done when" checks itself and accepts or returns the work. You review
at gates, with the evidence in one place. This matters more than the
questions: many more packets wait for a review than for an answer.

**Built (`upward.py`).** In a project with a funded gate, a parent's step says `review:` or `answer:` in its memento, and wpk checks it before the
commit and again when it carries it out:

- *Reviews:* accept, or return with what is missing. At most two returns, then it is yours. Only work that finished after the first gate was funded.
- *Answers:* `because` must quote the charter or an approved rule word for word. wpk refuses any question that grants a permission, sets money or
  settings, or starts work. All of a packet's questions, or none.
- *No silent stall:* the parent has 24 hours for a review and one hour for a question, and a question it looks at and leaves comes to you at once. You can
  act first at any time.
- *Changing an answer:* `wpk decisions <packet> --overturn D-012 -m "the new answer"` tells the packet that asked, its parent and the top packet.
- *A limit:* wpk checks that the quote is real, not that it settles the question. The overturned count in `wpk decisions` is the measure of that.

## 6. Budget and priority belong to the tree

**Budget.** Two different numbers, which should stay separate:

- **The envelope** (new): the most this tree may ever spend. You add to it; it never resets.
- **The pace** (exists, not configured here): what the whole pool may spend per day or week.

The top packet divides its envelope among its subs and can move money between them, but cannot create any. A step starts
only if its estimate fits in what is left, counting steps already running. **Running out is a normal stop, not a failure:**
the tree finishes its running steps, writes where it stands and what the next gate would cost, and waits. Adding budget starts
it again.

Releasing the envelope gate by gate gives you control: funding the next gate *is* the decision to go on.
Each gate report says what was spent against the estimate, so estimates can improve.

Interactive sessions in a tree's packets must count too, or the envelope is wrong by whatever you do by hand.
`wpk usage` already has those figures; they are estimates.

**Built (`funding.py`).** `wpk fund <packet> <usd>`, or a yes to a question with `sets: {fund_usd: N}`; the same question's `plan:` names the packets
the gate may start, so one answer does both. A sub's step starts only if its estimate fits, with one step kept for the top packet, which may go 10% of the gate over
to report. The top packet gets a note at two thirds, and when work first stops. Not built: dividing the money among subs, and counting your own sessions.

**Priority.** A sub takes its tree's class unless it has its own. Cores are shared between trees first, then inside a tree.
Inside a tree, the parent orders the work, best by what blocks the next gate.

Compute needs its own line. Simulation cores and tool licences may cost more than tokens at a company site, and nothing
charges them to a tree today. Start by reporting core-hours per tree. Licences can come later, with the LSF work.

## 7. Setting work aside: hold, then freeze

Packets can just sit there. What goes stale is the world around them: dependencies move, a tool is
upgraded, a fix lands upstream, a question stops making sense. So there are two levels:

| | Hold (days to weeks) | Freeze (months) |
|---|---|---|
| Starts nothing new | yes, whole tree, one action | yes |
| Off your boards, timers and watchers stopped | no | yes |
| Questions | stay | kept with the packet, out of your inbox |
| Files | untouched | commits pushed or bundled; what can be rebuilt is removed |
| Coming back | release it | a **thaw step** first |

**Freezing** writes a one-page summary: where it stands, what was next, open questions, the versions it was last known
to work with, and the command that proved it. It refuses while anything is uncommitted and not saved
(`wpk outstanding` already finds this). It removes only what a manifest can rebuild, and lists it first.

**Thawing** does not carry on where it left off. The first step rebuilds the workspace, reruns the proving command, lists
what changed since, and drops or rewrites stale questions. Then it proposes the next gate and its cost.

The proving command is the valuable part, and is worth recording at every gate even if a tree is never frozen.

**Built (`ptree.py`).** `wpk tree <packet> --hold | --release | --freeze | --thaw`, on any packet and all under it. Freezing writes `docs/dev/frozen.md`, takes
the packets off the boards, and refuses while anything is saved nowhere else. It removes no files. Thawing runs only the top packet, which looks at what changed
and asks for the next gate; funding that gate sets the rest going.

## 8. Order of work

| | What | Why here / check |
|---|---|---|
| T0 | **Measure, change nothing.** Per-tree spend and core-hours. Parents *predict* the answer to each sub's question, with the line it rests on; you still answer | two weeks shows how often a parent would have been wrong, before it can be |
| T1 | Tree controls: hold, class and core share for a whole tree | small, useful at once; a tree with 8 subs and one packet get equal shares |
| T2 | Charter and envelope, with interactive spend counted | a tree stops at its envelope and restarts when you add to it |
| T3 | Parents accept or return finished subs; gate reports | your review count falls to gates |
| T4 | Parents answer questions, within what T0 showed is safe; decision log | overturned entries stay rare |
| T5 | `signal`, `after`, `wait packet:` (S4) and worktree children (S6b) | an IP needs both: ordered work, and several workers in one repo |
| T6 | Freeze and thaw | freeze a real parked project, thaw it a month later |

T5 can run beside T1-T4. **Pilots:** a tree that already runs, for T0-T4. Then one small IP from spec to V2
for T5, before anything the size of a whole project.

### Risks

- **Errors get further before you see them.** A wrong assumption at the top is built on by every sub. Gates, and starting with
  few subs, limit the damage. So does telling subs to challenge the brief.
- **The parent becomes the bottleneck or fills its context.** It should read reports, not work, and keep the plan in files.
- **Agreement that looks like evidence.** A parent and its sub are often the same model, with the same blind spots. Checks a tool
  can run count for more than one agent approving another. Gate reviews could use a different model.
- **Coordination costs more than it saves.** Watch the planner's share of its tree's spend.
