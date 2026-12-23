# Long jobs

Status: **built** 2026-12-23 (`longjobs.py`). A step starts a command that takes hours, the packet sleeps, and it wakes when the
command ends or has something to say. This is the useful core of an older, larger plan that had wpk manage every core itself;
the batch system does that.

    wpk job submit --time 6h --cpus 8 --mem 16G --name regress -- make regress
    resume: wait job regress, at most in 8 hours        # in the memento

## What happens

1. **Submit** writes the job down. The scheduler starts it on the project's backend (this machine, SLURM, LSF), so the agent never
   names one. It is not the step's child, so the step can end. The sleeping packet holds no slot and spends nothing.
2. **It runs once**, in the folder it was submitted from, with the step's environment. Variables that look like secrets are left out
   (`TOKEN`, `SECRET`, `API_KEY`, ...), because the environment goes through a file.
3. **The packet wakes** and its prompt has a "Jobs" section: how it ended, how long it took, where the log is, and the log's last lines.

| Wakes the packet | |
|---|---|
| any end | passed, failed, stopped at its time limit, cancelled, or lost with its node |
| `wait job regress started` | a queued job begins |
| `wpk job signal "first 100 seeds passed"` | said by the job's own script; the job goes on |

`wait job a, job b` waits for all, `wait any job a, job b` for the first, `wait jobs` for every one not ended. A wait gives up after
a day unless `at most in` says otherwise; the job goes on.

## The result does not depend on the batch system

The job's wrapper writes the exit status to a file beside the log. SLURM or LSF is asked only whether a job without that file is
still alive. So accounting that is off, or `bjobs` forgetting old jobs, loses nothing. If a job is gone and there is still no file a
minute later, it is "lost". A job the batch system runs a second time does nothing.

## Limits

- `--time` is required. The wrapper stops the job then: TERM, and KILL 20 seconds later.
- One job may ask for 24 hours, and a project's jobs may hold 16 cores together; further jobs queue. `job_hours` and `job_cores` in
  `project.toml` change that (`wpk set`), or a yes to a question with `sets: {job_hours: 48}`. The refusal tells the agent so.
- A packet can't finish while a job of its own runs.

## When you step in

| You | Its jobs |
|---|---|
| drop the packet | are cancelled |
| freeze or hold the tree | running ones finish, and the result waits for the thaw; queued ones don't start |
| mark it done, or pause it | go on to their end |
| stop the pool | running ones go on; queued ones don't start |
| restart wpkd | go on; the new wpkd picks them up |

The packet's page lists its jobs, with the log's end and a Cancel button. They stay in `<packet>/jobs/<id>/` as history (the last 50).

## Not built

- `wait ci <run>`: most timed waits today are for CI.
- `wait job slurm:12345`, for tools that submit their own jobs.
- Sweeps (`--each`, "wake when 4 of 64 end").
- A job's compute is not counted as money or against a tree's budget.
