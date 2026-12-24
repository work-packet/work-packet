# Jobs and waits: plan

Status: **superseded** (2026-12-23) by `long-jobs.md`, the smaller version that was built. Below is the 2026-11-22 design, kept for the parts not built (sweeps, CI waits, one pool for every command).

## 1. The problem

Two agents on one machine can each start a `make -j$(nproc)` or a 32-way
regression, and the machine stops responding. That happens with or
without LSF/SLURM: today the scheduler admits *steps* (whole agent
sessions) against a size, but the commands an agent runs inside its step
are invisible to it. A step admitted at size `look` (1 core) can start a
64-core sim.

A second, related problem: when an agent needs something slow (a 2-hour
bench, a CI run), it has two bad options. It can keep the session alive
and poll, which holds a context window open and burns tokens. Or it can
end the step with `resume: in 30m` and guess.

So wpk needs to:

1. **Run a command with a resource request**, and either
   - run it *inline*: wait for room, run it, return the exit code; or
   - *submit* it: return a job id at once, and wake the packet when it ends.
2. **Wake a packet on other events** (a CI run finishing, a probe
   command succeeding), and start a new packet on one, so nobody sleeps
   on a guess or polls from inside a session.

## 2. What exists

From a survey of the code (details in the survey notes; file references
are current as of this date):

| Piece | Where | Gap |
|---|---|---|
| Sizes (`cpus`, `mem`, `time`, partition, …) | `sched/config.py:41` `Size`; `[sched.sizes.*]` | Used only for steps |
| Local pool limits and room gates | `sched/gates.py` (`fits`, `project_cores`, `too_big`, `spare_room`); `backends/local.py` counts, does not enforce | `Usage` is built from step/IDE job records only |
| LSF / SLURM backends | `sched/backends/lsf.py`, `slurm.py` | Wrap `wpk step` only |
| Job kinds | `sched/jobs.py:27` `kind: step \| ide` | No command kind |
| `wpk run -- <cmd>` | `jobs.py:193` | Records and logs a command; no request, no admission, wakes nobody |
| Waits | `clock.parse_resume`, `waiting.py` | `wait` accepts children and `request <id>` only |
| Poller | wpkd `Dispatcher.run()`, `dash/runner.py` `_watch_loop`; `wpk tick` without a daemon | No external wake sources |
| CI watcher | `docs/ci-watch.md`, built | Opens *new* packets; cannot wake an existing one |
| Triggers | `docs/triggers.md` | Design only; "watch" and "probe" sources listed as later |
| Prior sketch | `docs/long-running.md` §10 Q1 | The `job:` idea this plan builds |

Also: the agent is never told its own size (no `WPK_CPUS`), and
`prompts/protocol.md:336` forbids background work.

## 3. Design

### 3.1 One pool, one ledger

Commands and steps draw on **the same pool**. A command job is a
`JobRecord` of a new kind, `cmd`, so the existing gates count it with no
special cases. The pool is still `[sched] cores / mem / jobs`.

**wpkd is the only authority** (decided 2026-11-22). Every job, inline
or submitted, is admitted, queued and accounted by the dispatcher, so
one process holds the true picture of the pool and the board's numbers
are exact. The CLI never decides admission itself.

- **Transport: always TCP.** The job API is reached only over a TCP
  socket, never a unix socket, so the same path works from this machine,
  from a batch node, or from another host that shares `WPK_HOME`. wpkd
  opens this listener whenever it runs, whatever the board's own
  `listen` setting, and serves `/api/jobs` on it.
- **Discovery file.** `$WPK_HOME/run/wpk.sock` is a plain file, not a
  socket. It holds only what a client needs to connect:

  ```json
  {"host": "head01.example.com", "port": 41231, "token": "…",
   "pid": 81234, "started": "2026-11-22T14:03:11Z"}
  ```

  It is written atomically with mode 0600 in a 0700 directory, the same
  way the studio's render listener file is (`studio/renders.py:317`), and
  removed on clean exit. A client that finds the file but cannot connect,
  or finds a pid that is gone on the same host, treats wpkd as not
  running.
- **Environment variable.** A process wpkd starts may not see
  `WPK_HOME` (a batch node without the shared file system, a container).
  So wpkd puts the connection in the environment of everything it
  launches, steps and `cmd` jobs alike, through every backend (local,
  SLURM, LSF):

  ```
  WPK_DAEMON=head01.example.com:41231
  WPK_DAEMON_TOKEN=…
  ```

  A client looks for the connection in this order: `WPK_DAEMON` (with
  `WPK_DAEMON_TOKEN`), then `$WPK_HOME/run/wpk.sock`. Since the variables
  come from the wpkd that started the process, they stay right for that
  process's lifetime unless wpkd restarts on a new port. To make that
  rare, wpkd reuses the port in `wpk.sock` on restart when it is free;
  a client whose `WPK_DAEMON` stops answering falls back to `wpk.sock`
  if it can see it, and otherwise keeps retrying the same address for up
  to 10 minutes (the grant rules in "Persistence" apply meanwhile).
  The token in the environment is visible to the same user through
  `/proc` and, on a batch system, to its administrators; it grants only
  this wpkd's job API, and it changes on every wpkd start.
- **Address and auth.** The port is chosen by the OS unless
  `[sched] api_port` is set. The host defaults to loopback; `[sched]
  api_listen = "network"` binds the machine's address so batch nodes can
  reach it. Every request carries the token from the file, so anyone who
  can read `WPK_HOME` can submit jobs and nobody else can. A network
  listener follows the board's existing rule (`dash/server.py:263`): TLS
  is required beyond loopback.
- **Identity.** The caller identifies itself by `WPK_WPID`/`WPK_STEP`
  from its environment, so each job is tied to its packet and step.
- **Inline jobs get a grant.** For `job run`, wpkd queues the request and
  answers when room is granted (long-poll, with queue position in the
  interim). The command then runs in the *caller's* process, so output,
  cwd, env and the agent's tool timeout behave as now. The caller holds
  the grant with a heartbeat every 15 s and releases it with the exit
  code. A grant whose heartbeat stops for 60 s, or whose pid (same host)
  is gone, is reclaimed.
- **Submitted jobs are run by wpkd.** For `job submit`, wpkd starts the
  command itself (in its own session, through the backend), so it sees
  the exit at once through `on_exit` and wakes the packet with no polling.
- **Persistence.** Every grant and job is a `JobRecord` on disk. A
  restarted wpkd rebuilds the pool from the records and re-adopts running
  jobs by pid (in line with `docs/serve-restart-plan.md`); an inline
  caller whose wpkd went away keeps running and re-registers its grant
  when the new wpkd answers.
- **No daemon.** `wpk job` fails with "wpkd is not running for this home;
  start it with `wpk serve`" and exit status 75 (`EX_TEMPFAIL`), so the
  agent can report it. `wpk job run --unaccounted` runs the command
  anyway and records it as unaccounted, so the gap shows on the board.
  `wpk tick` does not admit jobs.

### 3.2 Lending the step's room

Without this, inline jobs deadlock: four 4-core steps fill a 16-core
pool, each asks for 8 cores inline, none fits, all wait forever.

While a step is blocked inside `wpk job run` (or has ended on
`wait job`), **its own reservation is lent to the pool**: `Usage` counts
the step at 0 cores while its `cmd` job is queued or running. The agent
is idle in that time, so this is honest. A step asking for more than the
pool total is refused at once (`too_big`), as steps are now.

### 3.3 The command

```
wpk job run    [--size S | --cpus N --mem M --time T] [--name X] -- <cmd...>
wpk job submit [same options]                                    -- <cmd...>
wpk job status|log|wait|cancel <id>
wpk job ls
```

- **`run`** waits for room (printing "queued: 12/16 cores in use, 2 ahead"
  every 30 s so the agent knows it is not hung), runs the command in the
  foreground with output to the terminal and to `jobs/<id>/log`, and exits
  with its exit code. This replaces `wpk run`; `wpk run` becomes an alias
  with the default size.
- **`submit`** hands the command to wpkd and returns the id at once. wpkd
  starts it in its own session (`setsid`) when room comes, so it outlives
  the step, and records its exit.
- Sizes come from the same `[sched.sizes]` table; raw `--cpus/--mem/--time`
  are allowed but capped by the project's `max_cores`.
- `--time` is a limit: past it the job gets SIGTERM, then SIGKILL.
- Inline jobs are refused when `--time` runs past `WPK_DEADLINE`, with
  the message "use `wpk job submit` and `resume: wait job <id>`".
- Queue order is the packet's class (`urgent` … `background`), with the
  existing ageing. Inline jobs go before submitted ones of the same
  class, since an agent session is waiting on them.

### 3.4 Telling the command its size

The job's environment gets `WPK_CPUS`, `WPK_MEM_MB`, and, unless already
set, `MAKEFLAGS=-j<N>`, `OMP_NUM_THREADS=<N>`, `CMAKE_BUILD_PARALLEL_LEVEL=<N>`.
The step's environment also gets `WPK_CPUS`/`WPK_MEM_MB` for its own size.

Enforcement stays as today: **counted, not enforced** (plan decision 8).
An optional `[sched] pin = "taskset" | "systemd-run"` can bind a local job
to N CPUs later; it is not in the first cut.

Load from outside wpk (a person's build, another tool) is not counted.
An optional gate, `[sched] max_load = 0.9`, holds new jobs while the
1-minute load average is above that fraction of the core count. Off by
default.

### 3.5 The agent never picks the system

An agent can't be expected to know whether this machine has SLURM, LSF,
or nothing, or which partitions and queues exist. So **all heavy work goes
through `wpk job`**, and wpkd decides where it runs. The agent states what
it needs (a size, or cores, memory and time); it never names a backend,
queue or partition, and it does not call `bsub`, `sbatch` or `srun`
itself. The protocol and the agent's prompt say this in those words, and
list only the sizes it may ask for.

wpkd's choice, per job:

- the project's `[sched] backend`, as for steps;
- a size may name its own backend (`[sched.sizes.quick] backend =
  "local"`), so small, short jobs skip the batch queue's latency;
- a job from a step that is itself running inside a batch allocation runs
  inside that allocation (`srun` within it, or the LSF equivalent) when
  it fits, and is submitted as a new batch job when it doesn't.

The batch mappings:

| | SLURM | LSF |
|---|---|---|
| `job run` | `srun -c N --mem M -t T <cmd>` | `bsub -K -n N -R … <cmd>` |
| `job submit` | `sbatch --wrap` | `bsub` |
| status | the backend's existing poll | same |

On a batch backend the external scheduler does admission; wpkd keeps the
`cmd` records so the board, the accounting and the wake path work the
same way everywhere.

### 3.6 Work launched around wpk

Not everything will come through `wpk job`. A regression tool may submit
its own batch jobs, an agent may ignore the protocol, and a build may
spawn more processes than its size says. wpkd watches for this, so the
accounting stays true and nobody is surprised by a full farm.

**Batch jobs submitted directly.** wpkd polls the batch system for the
user's jobs (`squeue -u`, `bjobs -u`, on the backend's existing poll
interval) and attributes each one it did not submit to a packet:

1. by a tag, where the system lets wpkd set a default through the
   environment of the steps and jobs it starts (an LSF project or job
   description, a SLURM comment or wckey; which fields work is checked
   per site in J6);
2. failing that, by working directory: a job whose cwd is inside a
   packet's workspace belongs to that packet;
3. otherwise it is listed as "outside wpk" on the Runner area.

Attributed jobs become `cmd` records with `origin: direct`. They count
in the project's usage, show on the packet's page, and can be waited on
(`resume: wait all direct` waits for every direct job of the packet;
named ones by their batch id, `wait job slurm:4412093`). wpkd never
cancels a job it did not submit, except through `wpk job cancel` by
someone who asks.

**Local processes beyond a step's size.** wpkd samples each running
step's process tree (from `/proc`, every 10 s) and records the cores it
actually uses. `Usage` counts the larger of a step's size and its
measured use, so admission doesn't hand out cores that are already busy.
A step that runs over its size for a minute gets a note delivered to it
(the `wpk note` path): "this step is using ~14 cores on a 1-core size;
run heavy commands with `wpk job run`". The board marks it too. Commands
run by `wpk job` are excluded from their step's measurement, since they
are counted as jobs.

### 3.7 Waking on jobs: one, all, or some

A packet often waits on many jobs at once: a parameter sweep, a
regression split into shards, a build on three configurations. Waits are
therefore over **sets of jobs**, not single jobs.

**Groups.** Jobs submitted with the same `--group <name>` form a group,
scoped to the packet. A sweep can also be submitted in one call:

```
wpk job submit --group sweep --size sim --each seed=1..64 -- ./run.sh --seed {seed}
wpk job submit --group sweep --each cfg=a,b,c --each opt=O0,O2 -- make CFG={cfg} OPT={opt}
```

`--each` expands to one job per value (or per combination), each named
after its values (`sweep/seed=17`). Every job is admitted separately, so
a 64-job sweep on a 16-core pool runs 16 at a time and the rest queue in
wpkd, with no slot held by the packet while it sleeps.

**Wait forms.** The memento names jobs, groups, or both:

```
resume: wait job 7f3a2c                       # one job
resume: wait all group sweep                  # every job in the group ends
resume: wait any group sweep                  # the first one ends
resume: wait 4 of group sweep                 # the first 4 end
resume: wait all group sweep, fail fast       # all end, or the first failure
resume: wait any job 7f3a2c, job 91be04
resume: wait all group sweep, at most in 6h   # time fallback, as today
```

- `all` is the default, as it is for children.
- `fail fast` wakes on the first job that exits non-zero, so a broken
  sweep doesn't run to the end before anyone looks.
- `N of` covers "enough results to decide", e.g. the first passing seed
  or a quorum.
- A wait on a group means the group's jobs *at the time the step ends*.
  Jobs added to the group later belong to the next wait.

**What happens to the rest.** Waking on `any` or `N of` does not stop the
other jobs; they keep running and stay accounted. The next prompt lists
them as still running, and the agent chooses: `wpk job cancel --group
sweep`, wait again on what remains (`wait all group sweep` covers only
unfinished jobs), or leave them. A packet that ends `done` while it still
has running jobs gets a warning on the board, and `[sched]
cancel_on_done = true` cancels them.

**Implementation.** `waiting.resolve()` / `_done()` learn `job:<id>` and
`group:<name>` targets; `wait_mode` gains `N` and `fail_fast`. When a job
ends, wpkd re-checks the waits of its packet and, if one is now
satisfied, calls the same wake path a child's stop does
(`executor.admin(pkt, "wake")`). A wait is checked once per job end, not
polled.

**The next prompt.** A wake after a job wait carries a summary, not every
log:

- counts: finished / passed / failed / running / queued / cancelled;
- a table of finished jobs: name, exit code, run time, log path;
- the last 40 lines of the log for each failed job (up to 5 of them), and
  for the job when only one was waited on;
- for a group with more than 20 jobs, the table is written to
  `jobs/groups/<name>.md` and the prompt links it, so a 500-job sweep
  doesn't fill the context.

`wpk job ls --group sweep` and `wpk job status --group sweep` give the
same view on demand.

**Session carry.** Today a packet woken from SLEEPING starts a fresh
session. After a job wait the old context is usually what the agent
needs. Recommendation: carry the session (`--resume --fork-session`)
when the wait was on jobs only and lasted under `[sched] carry_max`
(default 2 h), else start fresh from the memento. The memento is
written either way.

The protocol text changes from "never background work" to: run short
things inline with `wpk job run`; for anything over ~10 minutes, or
anything heavy, or a sweep, `wpk job submit` (with `--group`/`--each`) and
end the step with `resume: wait job` or `wait all|any|N of group`.
Raw `&` and `nohup` stay forbidden.

### 3.8 Other wake sources

Generalise `wait` targets into **conditions**, evaluated by wpkd's
`_watch_loop`, never by an agent session:

| Condition | Form | Checked by |
|---|---|---|
| child / request | as today | existing |
| job | `job <id>` | job end (3.7) |
| CI run | `ci <url>` or `ci pr <repo>#<n>` | the ci-watch forge code (`forges.py`, `pr.py`), every 2 min, backing off to 10 |
| probe | `probe "<cmd>" every 5m` | wpkd runs the command (5 s timeout, no shell features beyond argv); exit 0 wakes |
| file | `file <path>` | appears or changes |
| time | `at`/`in`, and `at most in` as the fallback | existing |

`any`/`all` as today. When a condition fires, the next prompt says which
one and what it saw (the CI run's conclusion and failing jobs, the
probe's output).

**Starting, not just waking.** A new packet may be created asleep on a
condition: `wpk new … --after "ci pr fw-hdl#212"`, and the dispatch skill
gets the same field. It is an ordinary SLEEPING packet with a
`waiting_on`, so nothing new is needed in the dispatcher.

This is the one-shot half of `docs/triggers.md`. Triggers (recurring,
root packet) should reuse the same condition code when they are built;
CI-watch's "open a new packet on breakage" stays as it is.

### 3.9 The board

- The Runner area shows the pool: cores and memory in use, split into
  steps and commands, and the queue.
- A packet's page lists its jobs (running, queued, finished, with log
  links) and, when sleeping, what it is waiting on in words: "waiting for
  CI run 18433 on fw-hdl#212 (running, 14 min)".
- Job records stay in `jobs/<id>/` so history shows past runs.

## 4. Phases

| # | Step | Status |
|---|---|---|
| J1 | `cmd` job kind in the dispatcher; TCP job listener; `run/wpk.sock` and `WPK_DAEMON` discovery; `/api/jobs` routes; grants with heartbeat and reclaim; step lending; rebuild on restart | not started |
| J2 | `wpk job run` (inline) with sizes, `--time`, env (3.4), `--unaccounted`; `wpk run` as alias | not started |
| J3 | `wpk job submit/status/log/wait/cancel/ls`; `--group`, `--each`; submitted jobs started by wpkd | not started |
| J4 | `resume: wait` on jobs and groups (`all`, `any`, `N of`, `fail fast`); wake on job end; summary in the next prompt; protocol text | not started |
| J5 | Session carry after job waits | not started |
| J6 | SLURM / LSF mapping for `cmd` jobs; backend choice per size; running inside the step's allocation | not started (needs a farm to prove) |
| J6a | Directly submitted batch jobs: poll, attribute (tag, cwd), account, `wait … direct` | not started (needs a farm) |
| J6b | Step process-tree sampling; measured use in `Usage`; over-size note | not started |
| J7 | Conditions: `ci`, `probe`, `file`; `--after` on new packets | not started |
| J8 | Board: pool view, per-packet jobs, wait descriptions | not started |
| J9 | Optional: `max_load` gate, CPU pinning | not started |

J1–J4 are the useful core: they stop the overload and remove in-session
polling for builds and sims. J7 is independent of J1–J6 and could go
first if CI waits hurt more today.

Tests: the fake model gets behaviours that call `wpk job run` and
`submit` + `wait job`; a pool of 4 cores with two packets each asking
for 3 proves queueing and lending; a 12-job `--each` sweep on that pool
proves `all`, `any`, `3 of` and `fail fast` wakes (with fake jobs that
sleep and exit with set codes); a fake forge proves `ci` waits.

## 5. Open questions

1. ~~Authority: lock file or wpkd?~~ **Decided: wpkd** (3.1), for central
   accounting.
2. ~~Steps on other hosts.~~ **Settled** (3.1, 3.5): reached through
   `WPK_DAEMON` or `wpk.sock`; a job from a step inside a batch
   allocation runs within it when it fits.
3. **Commands not run through `wpk job`.** Partly settled: wpkd now sees
   them (3.6) and nudges the step. Still open: should a Claude Code
   `PreToolUse` hook (`hookcmd.py`) also catch known heavy commands
   (`make`, `ninja`, `pytest -n`, simulators, `bsub`/`sbatch`/`srun`) and
   tell the agent to wrap them, before they start?
4. **Per-machine vs per-home pool.** The pool is per `WPK_HOME`. Two
   users, or two homes, on one machine don't see each other. A
   machine-wide ledger (`/tmp/wpk-<host>.lock`, or `/dev/shm`) would
   cover that; is it needed?
5. **Session carry default** (3.7): carry after job waits under 2 h, or
   always fresh?
6. **The board's unix-socket mode.** `[serve] listen = "unix"` still
   makes `$WPK_HOME/run/wpkd.sock` a real unix socket for the board
   (reached with `ssh -L`, `dash/server.py:155`). The job API ignores it
   and always uses TCP. Should the board's unix mode go too, leaving
   `run/wpk.sock` as the one discovery file for everything?
