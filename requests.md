# Upstream requests from the local edits in `packages/work-packet/`

Status: requests for an upstream agent. Written 2026-12-17 from uncommitted
edits made on 2026-12-06 directly in the read-only release
`packages/work-packet/` (HEAD `5b57559`), and checked against upstream
`origin/main` at `98d4c13`. Build and test in a disposable copy. Put the
resulting patches here next to this file.

The edits are saved here so that the release can be reset and fast-forwarded:

- `sched-duplicate-jobs.local.patch`: requests 1 and 2 (against `5b57559`)
- `journal-append.local.patch`: already fixed upstream, kept for reference
- `ide-forward-plan.md`: the untracked design doc (see "Other")

Summary:

| # | Request | Upstream `98d4c13` | Local patch |
|---|---------|--------------------|-------------|
| 1 | Grace period for a job the batch system doesn't list yet | not fixed | partial |
| 2 | A duplicate step job must not remove the live step's lease | not fixed | yes |
| - | Lines appended to the journal during a step | fixed, better | drop |

## 1. Don't mark a just-submitted job lost

The full request is `lsf-unknown-job-grace.md`. This section records what the
local patch already does and what it still lacks.

**Local patch.** `backends/__init__.py` adds
`UNKNOWN = "unknown to the batch system"`, which `Lsf.poll` and `Slurm.poll`
use as the LOST reason when a ref is missing. `Dispatcher.reap` skips a
state that is LOST with reason `UNKNOWN`, for a record that isn't RUNNING and
was submitted less than `UNKNOWN_GRACE_S = 120` seconds ago. Test:
`test_job_not_listed_just_after_submit_is_not_lost`.

**Still needed to meet `lsf-unknown-job-grace.md`:**

- A `JobState.unknown: bool` field instead of matching the reason string.
- A `[sched] unknown_grace` setting (default `"2m"`, `"0"` turns it off) in
  `SCHED_DEFAULTS` and the docs, instead of the constant.
- When the grace period runs out, `cancel(ref, hard=True)` before ending
  the job as lost, so a job that shows up later doesn't become an orphan.
- Tests for an IDE job: the record and the request are kept, and no second
  job is submitted. Also tests for the cancel, and for `unknown_grace = "0"`.
- `docs/scheduler.md` §5 and §11.

**Rebasing.** Upstream has changed `Dispatcher.reap` and `_ended` since
`5b57559`: host tracking, `ide.mark_stopped` and `_stuck`. Apply the change
to the new code rather than applying the patch as it is. `_stuck` ignores
LOST jobs, so a job held in the grace period doesn't count towards
`STUCK_LIMIT`.

## 2. A duplicate step job must not remove the live step's lease

Not covered by any other note here.

### Problem

When the batch system ends a step job whose lease names another host,
`Dispatcher._ended` calls `_free_lease(r)`. It removes the lease when the
host differs and `held["step"] == r.step`, and writes a note "removed the
lease of job N, which has ended".

A duplicate job for the same packet and step passes that check. Duplicates
happen when request 1 makes the dispatcher submit again, after a lost
requeue, or when someone submits by hand. The duplicate runs `wpk step`,
finds the lease held, and exits `LEASED` (3) without touching anything. wpkd
then sees it end and deletes the lease that belongs to the job still running
the step. The next fill can start a second executor on the same packet while
the first is mid-step. The lease is what is meant to prevent that.

### Wanted behaviour

`_free_lease` takes the job's end state and leaves the lease alone when the
job exited `executor.LEASED`: that job never held the lease. This is the
local patch:

```python
def _free_lease(self, r, st):
    ...
    from ..executor import LEASED
    if st.code == LEASED:     # it found another job's lease and left it alone; so do we
        return
```

with the call in `_ended` changed to `self._free_lease(r, st)`.

Worth checking upstream: whether the lease should also record the batch job
ref, so `_free_lease` can compare refs instead of relying on the exit code.
That would also cover a duplicate killed before it exits `LEASED`.

### Tests

The local patch's `test_job_that_found_the_lease_held_leaves_it`. With a
lease held by another host for step 1, `_free_lease` with
`JobState(DONE, code=LEASED)` keeps the lease, and with `code=1` removes it.

## Already fixed upstream: journal appends during a step

The local `_same()` in `executor.py` treated any lines added to the end of
`journal.jsonl` during a step as not the model's write. Upstream's
`_appended()` and `RUNNER_RECORDS`, with tests `session-hook`,
`write-journal` and `both-journal`, do this better: each added line must be
a valid record and not a type only the runner writes, and appended records
survive a rollback. Nothing to request. The local patch can be dropped.

## Other

- **`ide-forward-plan.md`** (2026-11-05, design only, never built). It
  proposed forwarding `http://localhost:<port>` links from web VS Code
  through a sandboxed `/fwd/<token>/` route. Upstream has since handled
  links with `ide_forward.js` and the xdg shim (`docs/desktop.md`), and
  `ide-open-local-html.md` covers local files. It has no `/fwd/` route, so
  a page served on a port in the IDE's job is still not reachable from the
  browser. Raise it upstream only if that case matters again (the case that
  found it was printing with `pdconsec.vscode-print`).
- **Outside work-packet:** `pdconsec/vscode-print` hard-codes
  `ws://localhost:<port>` for live refresh. It should build the URL from
  `location` so that it works behind a proxy. That is a request to the
  extension's author, not to work-packet.


## Status (2026-12-17): done upstream, uncommitted

Both requests are built in the working tree on `main` (after `76d4ddf`); the
diff is `sched-unknown-grace-and-lease.patch` next to this file.

- **1.** `JobState.unknown` (set by `backends.unknown()`, used by `Lsf.poll`
  and `Slurm.poll`); `[sched] unknown_grace` (default `"2m"`, `"0"` none) in
  `SCHED_DEFAULTS`, validated. `Dispatcher.reap` holds a job that is unknown and
  not RUNNING until the grace runs out, then `cancel(ref, hard=True)` and ends it
  as lost. A RUNNING job that vanishes is lost at once, as before. Docs:
  `scheduler.md` §5.5, §10, §11 and `spec.md`.
- **2.** `_free_lease(r, st)` returns when `st.code == executor.LEASED`. Also
  taken up: the lease records `"job"` (`SLURM_JOB_ID`/`LSB_JOBID`), and
  `_free_lease` leaves a lease naming another job, which covers a duplicate
  killed before it exits `LEASED`. `spec.md` §4.5 updated.
- Tests: 5 in `test_sched_dispatch.py`, 1 IDE in `test_sched_ide.py`, 3 in
  `test_sched_slurm.py`; `test_sched_lsf.py` checks `unknown`.
