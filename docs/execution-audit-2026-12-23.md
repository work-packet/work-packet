# Execution audit: packets against interactive sessions

Period: 2026-12-09 to 2026-12-23. 1,414 steps in 58 packets, 240 h of step time, $1,284 at list price.
Time you spent answering, reviewing or driving a packet is left out.

## Answer

- **The scheduler costs about 1%.** Going from one step to the next takes 10 s (median), 2.5 h in total.
- **Fresh starts cost little time but a lot of tokens.** Reading in and handing over take 7.5% of step time and 40% of step cost.
- **Cost is roughly level with interactive work**: somewhere between 20% cheaper and 20% dearer, depending on how the hand-over is counted.
- **The time goes on commands.** 79% of step time is the model waiting for a build, simulation, test run or CI, usually with about one CPU thread busy.

## Where step time goes

998 successful Opus steps have a transcript in this machine's `~/.claude` (199 h). The rest, mostly run on p5810, were left out. They
could have been counted: each step's own `transcript.jsonl` has times too. That was found only afterwards.

| | Hours | Share of time | Share of cost |
|---|---|---|---|
| Waiting for commands | 157 | 79% | - |
| Model, doing the work | 27 | 14% | 59% |
| Model, reading in (up to the first change or long command) | 7 | 3% | 25% |
| Model, handing over (outline, summary, memento) | 8 | 4% | 15% |

Between steps (all 1,414): 2.5 h over 923 direct transitions. About 8 of the 10 s is wpkd not having noticed the end of the step:
it polls SLURM every 15 s. SLURM itself starts the next job in about 1 s.

## Against interactive sessions

96 terminal sessions on Opus 5.5/5.6 with at least 20 model calls, sub-agents not included.

| | Runner steps | Interactive |
|---|---|---|
| Mean context per call | 52k | 127k |
| Cost per million output tokens | $59 | $76 |
| The same, in the 18 packets that had both | $59 | $75 |
| Output tokens per second of model time | 118 | 93 |
| Cost spent reading in | 25% | 10% |
| Shell commands run in the background | 2 of 22,326 | 180 of 6,906 |
| Time waiting for a person | none | 416 h |

- 34% of a step's output tokens are reading in and handing over. Leave them out and the runner costs about $90 per million, not $59.
  That is the "20% dearer" end. It overstates the gap, because an interactive session also reads in and also talks to you.
- Output tokens stand in for work done. Nothing here measures quality, and the two kinds of session do different work: interactive
  ones hold more planning and discussion.
- Interactive sessions wait for commands too. Their share is not comparable, because background waits overlap with your own absence.

## What is being lost

**1. Commands run one at a time, on one thread.** CPU threads busy, averaged over the job's wall time:

| Job size | Threads busy | Wall time with under 1.2 threads busy |
|---|---|---|
| 2 CPUs | 0.9 | 78% |
| 4 CPUs | 1.5 | 55% |
| 8 CPUs | 1.0 | 85% |

A larger job size alone does not help: 8-CPU steps used one thread. The commands have to be made parallel.

**2. Long commands are cut into 10-minute pieces.** 243 calls ran for 9.5 minutes or more, 39 h in all, over half of them in
fw-hdl-gpform. At least 49 calls in the period show a kill or timeout status; how much work was redone is not measured. Another
1,379 model calls ($91) did nothing but wait. `wpk job submit` (2026-12-23) is the fix, but only psslift-pss-uvm has used it so far.
There have been 3 near-cap calls in the 131 steps since.

**3. Steps are small for this model.** Reading in and handing over are 61% of the cost of steps under $0.60, and 34% of steps over
$1.50. The 80k context limit was set when cached context was dearer. On Opus 5.5/5.6 a cached token costs 1/20 of a new one.

**4. Out-of-memory kills go unnoticed.** SLURM reported one in 44 steps. All 5 steps whose model process was killed (9 attempts) are
among them. In others a test run was killed and the step carried on. The event log records it, but nothing in wpk acts on it.

## Changes, in order

1. **Tell each step how the last one used its time**: "2.1 h waiting, 1.0 of 8 threads busy, 6 commands hit 10 minutes", with the
   instruction to run tests and sweeps in parallel or submit a job. The protocol already says this in general; no step sees its own numbers.
2. **Push long commands to jobs.** When a call passes about 9 minutes or is killed by its timeout, have the hook name `wpk job submit`.
   This frees the slot and stops restarts. It does not make the command itself faster.
3. **Try `step_context_tokens` at 140k** on one or two packets. Estimate: merging two steps saves up to $0.44 of reading in and
   handing over, and adds about $0.15 of cached reads, so 7-14% of cost. Merging three is about break-even. Check failures and rework, not only cost.
4. **Act on out-of-memory**: say so in the next step's prompt and give it a larger size.
5. **Have a finishing step wake wpkd** (`home_lease.poke` exists, for the same host), or set `[sched.slurm] poll = "3s"`. Saves about
   2 h per two weeks. Also, `started` events are stamped at the poll, so they read about 15 s late.

Keep: fresh sessions per step, SLURM, one step at a time within a packet.

## Method

Sources: `history.db` (steps), packet journals, `sched/events-2026-12.jsonl`, `ledger.db`, and Claude Code transcripts. Prices are from
`prices.toml`; they reproduce the harness's own total within 0.5%. A gap with a hand-off, session or admin entry, or over 60 s, counts as
yours, not the scheduler's. Reading in ends at the first file change or command over 20 s, found by pattern, so the split is approximate.

Scripts: `tools/exec-audit/`. From that folder run `run1.py`, `run2.py`, then `cmp.py` (they write `.pkl` files there). The CPU, memory
and near-cap figures came from one-off queries that were not kept.
