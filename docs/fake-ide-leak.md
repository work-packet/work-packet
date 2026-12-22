# Leaked `fake_ide.py` / IDE server processes

Status: **fixed 2026-12-18** (uncommitted). 54 orphaned `fake_ide.py`
processes had built up across test runs going back to 2026-12-05.

## What was changed

- `src/work_packet/sched/ide_job.py`: `run_tcp` and `run_mtls` install their
  SIGTERM/SIGINT handlers before starting the server; a stop that arrives
  while `started()` runs sets a flag, and the server is stopped once it
  returns (fix 1). The server is started with `PR_SET_PDEATHSIG` = SIGTERM, so
  it is stopped if its wrapper is SIGKILLed (fix 2).
- `src/work_packet/model.py`: `_parent_death_hook()` became
  `parent_death_hook(sig=SIGKILL)` so `ide_job` can reuse it.
- `tests/test_sched_ide.py` `home` fixture (also used by `test_ide_idle.py`):
  still SIGKILLs the wrappers, as the hard cancel does, then waits up to 10 s
  for every server in `tmp_path/pids` to exit, kills any that didn't (and the
  fake's sleeping child), removes the `/tmp/wpk-ide-*` home, and fails the test
  if a server outlived its job (fix 3).

Verified: the three IDE test files pass (42) with no processes left; the three
leaking tests passed 6 times in a row with nothing left. With the old
`ide_job.py` the new teardown check fails both `test_ide_idle` tests.

Remaining gap: the death signal reaches only the server process, not its
group. With `fake_ide.py` its `sleep` child is left (the fixture kills it);
with `code serve-web`, a child that doesn't exit when the server does would
still be orphaned after a SIGKILL of the wrapper.

## How the server is launched and stopped

- `Local.submit` starts the job wrapper (`python -m work_packet.sched.ide_job`)
  with `start_new_session=True` (`src/work_packet/sched/backends/local.py:72-73`).
  The job ref is `<wrapper pid>:<start ticks>`.
- The wrapper starts the server (fake_ide here, `code serve-web` in
  production) with `start_new_session=True` too (`src/work_packet/sched/ide_job.py:299`),
  so the server has its own session and process group.
- `Local.cancel` does `os.killpg(wrapper_pid, ...)` (`local.py:110`), which
  reaches only the wrapper's group. Stopping the server depends on the
  wrapper's SIGTERM handler (`ide_job.py:199-202` in `run_tcp`, `:229-234` in
  `run_mtls`) and its `finally` (`:218`, `:259`).
- So a SIGKILL to the wrapper, or a SIGTERM that arrives before the handler
  is installed, leaves the server orphaned. `tests/fake_ide.py` never exits on
  its own: it doesn't watch its parent and sets no PDEATHSIG.
- Not the cause: the `pids` file is correct. The `/tmp/wpk-ide-*` homes are
  never removed, which is a separate small leak.

## Root cause 1: the fixture's SIGKILL reaches only the wrapper

The `home` fixture teardown (`tests/test_sched_ide.py:36-42`) SIGKILLs the
wrapper's process group. The wrapper can't forward a SIGKILL, so the server
survives.

- `test_a_stopped_ide_starts_again_only_when_you_ask` (`tests/test_ide_idle.py:172`):
  reproduced.
- `test_another_size_restarts_the_job` (`tests/test_ide_idle.py:226`): leaks
  the same way; found by reading the code, not run.
- Production has the same gap: the dispatcher's hard cancel after
  `KILL_AFTER_S` (`dispatcher.py:22`, `:189-190`) and the unlisted-job cancel
  (`:199`) kill only the wrapper.

## Root cause 2: SIGTERM can arrive before the handler is installed

`ide_job.main.started()` starts the server (`ide_job.py:299`), then runs
`ide_launch.update`, `collect` and `watch_work` (`:300-307`). Only after it
returns does `run_tcp` install its SIGTERM handler (`:201`; `run_mtls` has the
same gap at `:233`). A SIGTERM in that window kills the wrapper with the
default action, and the server is already detached.

- `test_the_waiting_page_and_an_agent_taking_the_room` (`tests/test_sched_ide.py:258`)
  stops the job as soon as its record exists. It leaked in 5 of 6 back-to-back
  runs (job finished with code -15, server still running).
- Production hits this whenever someone stops an IDE right after starting it.

## Proposed fix

1. **Close the race in `ide_job.py`.** Install the SIGTERM/SIGINT handlers
   before the server's `Popen`. The handler sets a `stopping` flag and signals
   the server if it exists; after `started()`, stop the server's group if the
   flag is set. Alternatively, block the signals with `pthread_sigmask` around
   `started()`. Do this in both `run_tcp` and `run_mtls`.
2. **Make the server die with the wrapper.** Use a `preexec_fn` that calls
   `prctl(PR_SET_PDEATHSIG, SIGKILL)`. Or have the hard cancel/reaper also
   `killpg` the server pid that `ide_launch.update` already records
   (`ide_job.py:302`).
3. **Test-side safety net in the `home` fixture.** SIGTERM the wrapper group,
   wait briefly, then SIGKILL. Also `killpg` each pid in `tmp_path/"pids"`,
   `rmtree` the home dir, and assert no `fake_ide.py` is left (as
   `test_ide_mtls.py:248` already checks with `pgrep`).

Fix 1 alone fixes the waiting-page test. The other two tests need fix 2 or 3.
Fix 2 is what prevents orphaned `code serve-web` servers in production.
