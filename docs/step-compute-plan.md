# Steps that know and use their compute

From the audit in `docs/execution-audit-2026-12-23.md`: 79% of step time is spent waiting for commands, with about one CPU thread
busy whatever the job size. This plan tells steps what they have, has them report what they could use, and has wpk adjust.

## Status

| Step | What | State |
|---|---|---|
| P1 | Notice a finished step in 3 s, not 15 s | installed 2026-12-24 |
| P2 | Context limit 140k on Opus 5.5 and 5.6 | installed 2026-12-24 |
| P3 | Commands may run 45 minutes | installed 2026-12-24 |
| P4 | Each step is told its cores and memory, and how the last step used them | installed 2026-12-24 |
| P5 | A step reports how much compute the next one can use | installed 2026-12-24 |
| P6 | Memory goes up after an out-of-memory kill | installed 2026-12-24 |

Installed 2026-12-24 (`bcc3239`): the new version went on the shared wpk, then the home's config.toml got `[sched] step_cpus = 8` and
`[sched.slurm] poll = "3s"`, then wpkd was restarted. Keep that order elsewhere: the old version rejects `step_cpus`.

Built differently from the text below: the claims are kept in the journal and are not on the board yet. Out-of-memory is only
noticed on SLURM, not on LSF.

## P1. Notice a finished step sooner

`[sched.slurm] poll = "3s"` in the home's config.toml; no code. A poke from the finishing step is not enough by itself: SLURM still
lists the job as running at that moment. Also stamp the `started` event with SLURM's start time.

## P2. Context limit

A new built-in profile for `claude-opus-5-5*` and `claude-opus-5-6*` with `step_context_tokens = 140000`. Other models stay at 80k.
Steps record their profile, so `wpk stats` compares before and after. Watch cost per finished item, failed attempts and rework.

## P3. The 10-minute limit

It is Claude Code's own cap on one command. `BASH_MAX_TIMEOUT_MS` raises it; wpk does not set it today.

- Set it to 45 minutes for steps. Leave the default (when the model names no timeout) alone, so a hung command still stops early.
- Why not higher: the prompt cache lasts an hour. A longer command loses it, and the whole context is paid for again.
- Holding the job is cheap: usually no more than two steps run at once.
- `protocol.md` says "over about 10 minutes" in two places. Change both: up to 30 minutes, run it in the step; longer or unknown, `wpk job submit`.
- A step is killed at 120 minutes, and the warning only appears between commands. A command whose timeout runs past the step's
  deadline must be refused, with the time left in the message.

## P4. Tell the step

Today a project with one allowed size is told what it has. A project with several gets the list, but not which one this step is
running in. Every step should get:

    ## This step's compute
    You have 8 CPU threads and 24 GB. Run independent builds, tests and simulations at once, up to that.
    Last step: 2.1 h, 85% of it waiting for commands; 1.0 of 8 threads busy; peak memory 3 GB.
    Longest: `pytest tests/e2e` 24 min.

- Also export `WPK_CPUS` and `WPK_MEM_MB`, as `wpk job` already does, so scripts can use them.
- SLURM accounting has CPU time and peak memory. The transcript has the time spent in commands.

## P5. The step reports back

An optional memento field, written by the step that knows what comes next:

    compute: {cpus: 8, mem: 16G, why: "6 independent simulations, about 2 GB each"}
    compute: {cpus: 1, why: "one synthesis run, single-threaded"}

- wpk picks the smallest size that holds it, within what the project allows. `size:` still works.
- The next step sees the claim and, later, what was measured. After two steps that used under a quarter of the cores they asked for, wpk goes back to
  the default size and tells the step why.
- `why` is kept: "single-threaded" on the same command many times is a tool worth making parallel.

**Decided 2026-12-23:** any project may use up to 8 CPUs without asking. It is `[sched] step_cpus = 8` in the home's config.toml; the default
for other homes is 0 (only the project's own sizes).

## P6. Memory

Since 2026-12-09, 37 of 1,191 step jobs had an out-of-memory kill. They cluster: svcheck-revisit had them at steps 39, 41, 42, 43 and 44.

- **Up:** after a kill, the packet's next step, or the retry, gets double the memory with the same CPUs: 6, 12, then 24 GB. At 24 GB the step is told to run less at once, or ask the owner.
- **It stays up** for that packet. A bump that lasted one step would miss the clusters.
- **Down:** after 10 steps in a row whose peak was under half of the lower amount.
- **Tell the step**: "the last step's job ran out of memory at 6 GB and a command was killed; you have 12 GB. Treat its results as suspect."
- Go up only on SLURM's out-of-memory state, not on peak memory. 153 of 904 jobs with 6 GB peaked at the limit but only 36 had a kill;
  the rest is probably file cache, which the kernel gives back.
- Replayed on the period: 10 packets had a first kill nothing could predict. Up to about 25 of the 37 would have been avoided, if double was enough.

Memory is the scarcer resource (45 GB on a9550, 57 GB on p5810), so this must raise memory alone, not move to a size with more CPUs.

## Order

P1 to P3 are small and independent. Then P4 and P6, which share the accounting. P5 last: it needs P4's figures to check claims against.

## Check

Run `tools/exec-audit` again two weeks after P4. Success: more threads busy during commands, fewer calls at the time cap, no repeated
out-of-memory kills in a packet, and cost per finished item no higher.
