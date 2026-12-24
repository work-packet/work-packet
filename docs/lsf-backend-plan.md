# A generic, customizable LSF backend

Status: **proposal, 2026-12-22. No code changed.** Next: L0.

## Where we are

- `src/work_packet/sched/backends/lsf.py` is a built-in LSF backend: submit, poll, cancel, list, memory and resource
  strings, preemption handling, IDE jobs. Its tests pass, but only against a fake LSF.
- A **custom** backend runs in a corporate environment (owner, 2026-12-22). Its code is not in this repo.
- So the job is not a new backend. It is to make the built-in one good enough that a site customizes it instead of
  replacing it, using the corporate one as evidence.

## What a site can already set

| Where | Keys |
|---|---|
| `[sched.lsf]` | `queue`, `project`, `extra` (any `bsub` flags), `bin` (a directory of wrapper scripts), `poll` |
| `[sched.sizes.*]` | `queue`, `resources` (merged into `-R`), `extra`, `env`, cpus, memory, time |
| `[sched]` | `node_env` (shell run on the node first) |
| Site package | its own backend class through `work_packet.sched_backends`, under a name other than `lsf` |

## Gaps

"Shown" = reproduced by calling the code. "Site" = depends on farm configuration, to confirm on a real farm.

| # | Gap | Effect | Kind |
|---|---|---|---|
| 1 | Job times without a year are read as this year | On Jan 1, a job started Dec 31 gets a start 12 months ahead; one that spans New Year is recorded with a run time of 0 | Shown |
| 2 | A job `bjobs` no longer lists is "lost", with no fallback to `bhist`. SLURM falls back to `sacct` | If wpkd is down longer than LSF keeps finished jobs, exit status and CPU time are gone and the job is logged as lost | Shown; retention time is Site |
| 3 | Memory is always sent as a bare number of MB, for the whole job | Farms may read the number in other units, or per slot. Then jobs ask for far too much or too little | Site |
| 4 | Memory is reserved but not limited (`-M`) | Some farms require or enforce a limit; `extra` can add a fixed one, not one that follows the size | Site |
| 5 | `nodes()` is not implemented | `jobs = "auto"` works on SLURM only | Shown |
| 6 | Relies on `bjobs -json` and standard `bsub` output | Older LSF, or a submit wrapper that prints something else, needs a full custom backend | Site |
| 7 | `bash -c "<command>"` is passed through `bsub` | Quoting has been tested only with the fake | Site |
| 8 | No documented way to subclass `Lsf` | Sites copy it or start over | By reading |

## Plan

| Step | What | Check |
|---|---|---|
| L0 | List what the corporate backend does differently, without site names or paths. Sort each into: setting, hook, or site-only | the table above is corrected and ranked |
| L1 | Fix gaps 1 and 2 | tests for New Year and for a job only `bhist` knows |
| L2 | Settings: `mem_unit`, `mem_per` (job or slot), `mem_limit` | the exact `bsub` line for each combination |
| L3 | Make `Lsf` a supported base class with small documented hooks: `submit_argv`, `parse_submit`, `query`, `classify_exit`, `resource_string` | a sample site subclass of under 40 lines runs the shared backend tests |
| L4 | `wpk sched doctor` on LSF: reports version, JSON support, memory units; the probe job checks quoting and the memory it got | run on the real farm |
| L5 | Move the corporate backend onto L3 | it shrinks to its site-specific parts; a few days of steps and IDEs |
| L6 | `nodes()` from `bhosts` and `lshosts`, for `jobs = "auto"` | same tests as SLURM; optional |

L0 comes first because it replaces guesses with evidence. L1 does not depend on it.

L3's tests should ship as something a site package can import, so a custom backend can prove itself without this repo's
test tree.

## Out of scope

Job arrays, counting sub-jobs a step starts, and submitting as another user.
