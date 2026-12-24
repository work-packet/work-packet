# Restarting wpkd without losing IDE sessions

Status: **built, not committed** (2026-11-07). One check remains: step 0's
manual check that a live browser tab reconnects.

## Status

| Step | State | Note |
|---|---|---|
| 0. Checks | partly | Local steps can be adopted (ref = pid:start, records on disk), so `--force` leaves them running. **Still to do by hand:** check that a real serve-web tab reconnects through `/ide/<key>/` across a restart, and confirm `KillMode` on a systemd install. |
| 1. Shutdown modes | done | `Board._restart_request` / `_wait_steps` / `_on_stop` in `dash/server.py`; `Backends.detach()`; `Runner.halt/abandon/running`, `stop(release=False)`; `Dispatcher.no_drain` |
| 2. Exec in place | done | `dash/restart.py` (request/status files, preflight, `exec_self`); the exec runs in `cli.cmd_dash` after `asyncio.run` returns |
| 3. Lease across exec | done | option (b): `HomeLease._ours()` under `WPK_RESTARTED`; `HomeLease.keep()` |
| 4. Listening sockets across exec | skipped | optional; the port is closed for a second or two |
| 5. Adopt IDEs at startup | done | `Backends.adopt()` / `Backend.adopt()` on every start; dead leftovers cleared, launch ended |
| 6. Forward tokens across exec | done | `Tokens.save/load`, `$WPK_HOME/run/fwd-tokens.json` |
| 7. CLI, systemd, docs | done | `wpk serve --restart [--force] [--wait S]`; `ExecReload` and §5 text in server.md; vscode-plan.md lifecycle note. No board button. |
| 8. Tests | done | `tests/test_serve_restart.py` (11, including one end-to-end test with a real detached wpkd, a fake IDE and a hanging step). Full suite: 1431 passed, 15 skipped. |

### Review before building (2026-11-07)

Changes since the plan was written:

- **Collaboration parts 1 and 2** (a6a8b71, 06489da) added:
  - presence beacons: the IDE's `__wpk/vis` and shells' presence records. The
    beacon is browser JS and keeps working after a restart.
  - `wpk run` jobs (`jobs.run_detached`). They start in their own session, so
    they already outlive wpkd.
  - New runner passes, which are threads and stop with the runner.
- `Board.run`'s shutdown, `cmd_serve` and the lease were unchanged, so the
  plan still applied.
- The uncommitted `ide_forward.py` work (HTML rewriting, nosniff) doesn't
  conflict. `Tokens.save/load` were added next to it.

Things found while building that the plan missed:

- **Reaping after the exec.** IDE servers and local steps that the old image
  started are still children of the new one, which has no `Popen` for them.
  - `ide._alive` now `waitpid`s an adopted zombie.
  - `Local.poll` reaps an adopted child and gets its real exit code
    (`_reap`, checked against its start ticks).
  - Without this, they would stay zombies until wpkd exits.
- **Waiting runs before shutdown, not inside it.** `_wait_steps` runs after
  `_stop` is set but before anything closes, so the board keeps serving while
  it waits. SIGINT/SIGTERM during the wait turns the restart into a stop
  (`_on_stop`). Once shutdown begins (`_closing`), it can't be called off,
  because the IDEs are already detached.
- **The request/status protocol.** `run/restart.json` carries
  `{id, force, by}`. `run/restart-status.json` answers with
  `{ids, state: waiting|failed|done, msg}`. A second `--restart --force`
  joins the restart under way and upgrades it. The exec'd image gets the ids
  in `WPK_RESTARTED` and removes the variable from its environment, so
  children don't inherit it.
- **`--wait` on a restart.** If steps are still running when `--wait` runs
  out, the CLI exits 0 with "still waiting…", as `--stop` does.

## Problem

Restarting `wpk serve` kills every VS Code server it manages, including the
Claude/Codex sessions in their terminals. That happens with a code upgrade,
a config change, or a wedged board. Nothing forces it:

- Each `code serve-web` / `openvscode-server` starts with
  `start_new_session=True` (`dash/ide.py` `Backend._start`), so wpkd exiting
  doesn't reach it.
- A clean exit (SIGINT or SIGTERM: `wpk serve --stop`, Ctrl-C,
  `systemctl stop`) runs `Board.run`'s `finally` (`dash/server.py`). That
  calls `self.ide.stop()`, which `killpg`s each server and deletes its
  `serve.pid` and `serve.sock`.
- `Backend._adopt()` can already take over a live server from `serve.pid` and
  the socket, and keep its `launch_id`. Today it only gets the chance after a
  crash, because a clean exit deletes the files it needs.
- Under systemd, the unit in `server.md` §5 has no `KillMode`, so the default
  `control-group` kills everything in wpkd's cgroup on stop, IDE servers
  included. Skipping `ide.stop()` alone would not help there.
- Job-backed IDEs (`JobBackend`) already survive. Their `stop()` leaves the
  job alone, and the next wpkd re-attaches to it.

## Design: restart in place with `exec`

A restart request makes wpkd close down **without** the kills, then
`os.execv` itself. Effects:

- The pid stays the same, so systemd sees no stop and no cgroup kill happens.
  The IDE servers keep their parent, and `--detach` / `--ensure` and the pid
  in the lease still hold.
- The new image loads new code and config, so this is also how an upgrade
  takes effect.
- The new wpkd adopts the IDE servers through the existing `_adopt`. Browser
  tabs lose their proxied WebSocket for a moment and the workbench reconnects.
  Step 0 confirms that this really happens through our proxy.

A plain stop keeps today's behaviour: it stops everything, IDEs included.

### Trigger

- **SIGUSR2**, the same signal nginx uses for a binary upgrade. SIGHUP is
  avoided on purpose: a wpkd in a terminal gets SIGHUP when the terminal
  closes, and that must not turn into a restart that writes to a dead tty.
- `wpk serve --restart` sends SIGUSR2 to the lease holder, with the same host
  and `_is_wpk` checks as `_stop_wpkd`. It then waits for the new image to
  write its state file (`read_state(h)` showing a newer `started`), or reports
  a failure from `log/wpkd.log`.
- The systemd unit gets `ExecReload=/bin/kill -USR2 $MAINPID`, so
  `systemctl --user reload wpkd` works too.

### What happens to each part on restart

| Part | On stop (today, unchanged) | On restart |
|---|---|---|
| Local IDE servers | killpg, pid/sock removed | left running, files kept, adopted after exec |
| Job IDEs | left (already) | left (already) |
| Claude/Codex sessions in the IDE | die with the IDE | live: they belong to the IDE server |
| IDE session collectors (`ide_sessions`) | rebuilt from disk | rebuilt from disk; `launch_id` kept by `_adopt` |
| `/fwd/<token>` forwards | lost | written to a handoff file and reloaded (step 6) |
| Browser shells (`dash/shells.py`) | SIGHUP | **still lost**, see "Not in scope" |
| Studio agents (`dash/agent.py`) | killed | killed, as today; see "Not in scope" |
| Runner steps | waited for | waited for; `--force` doesn't wait (step 1) |
| DFM events listener | stopped, rebound | stopped, rebound; a step that sends events during the gap loses them |
| Render listener | stopped | stopped, rebound on a new port; the listener file is rewritten |
| Listening sockets | closed | passed across the exec (step 4) or closed and rebound |
| State file, unix socket | removed | not removed; the new image overwrites them |

## Steps

### 0. Checks before building

- Verify that a `code serve-web` workbench in a browser reconnects through
  `/ide/<key>/` after wpkd goes away and comes back. Do it by hand: SIGKILL
  wpkd with an IDE open, start it again, and watch the tab. The crash path
  already adopts, so this tests the reconnect alone. Also note how long a gap
  the workbench tolerates before it gives up, and whether a Claude session in
  a terminal stays attached.
- Check whether the **local** scheduler backend's step processes survive wpkd
  and are adopted (scheduler.md §5.4, the §757 table row). This decides
  whether `--force` leaves running steps for the new image to adopt or kills
  them and records them as lost (step 1).
- Run `systemctl --user show wpkd -p KillMode` on a real install to confirm
  it's `control-group`.

### 1. Shutdown modes

- Split `Board.run`'s `finally` on a `self._restart` flag, set by a SIGUSR2
  handler next to the SIGINT and SIGTERM ones.
- In restart mode:
  - call a new `Backends.detach()` instead of `ide.stop()`. It cancels each
    idle task and drops the `Backend` objects, but leaves the processes,
    `serve.pid`, `serve.sock` and the open `launches.jsonl` entry alone.
  - don't unlink the state file or the unix socket path.
- **Runner (decided 2026-11-06): wait by default, `--force` overrides.**
  - By default, a restart does what a stop does: it starts no new steps,
    waits for the running ones, and then execs. The board keeps serving and
    the IDEs keep running while it waits. The CLI says
    "waiting for N running steps (--force to restart now)".
  - With `--force`, it doesn't wait. If step 0 shows the scheduler backend
    adopts running steps, it leaves them running and the new image adopts
    them. If it doesn't, `--force` kills them and records each one as a lost
    attempt that doesn't count against the step (the `--lost` marker,
    scheduler.md §5.5), so nothing is left orphaned.
  - A plain SIGUSR2 can't carry `--force`. `wpk serve --restart` writes
    `$WPK_HOME/run/restart.json` (`{"force": true, "by": ..., "at": ...}`)
    before it signals, and the handler reads the file and deletes it. A
    SIGUSR2 with no file, such as `systemctl reload`, means the default:
    wait.
  - Running `--restart --force` again while a restart is already waiting
    upgrades it to force.
- Shells and agents shut down as they do today.

### 2. Exec in place

- After the `finally` (with the loop closed and `asyncio.run` returned), the
  `cmd_serve`/`cmd_dash` path calls `os.execv(sys.executable, argv)`. Do it
  after the loop has exited, not from inside it.
- argv: `[sys.executable, "-m", "work_packet", "serve", ...]`, rebuilt from
  the original parsed args with `--detach`, `--ensure` and `--restart`
  removed. The process is already detached at this point.
- Set `WPK_RESTARTED=1` in the environment so the new image logs
  "restarted" and runs the restart-only startup steps (step 6, plus the
  socket inheritance from step 4).
- **Preflight before exec:** run
  `[sys.executable, "-m", "work_packet", "--version"]` (or an import check)
  as a subprocess. If it fails, for example after a broken upgrade, log the
  error and carry on running the old image instead of exec'ing into a crash.
  Do this *before* tearing anything down, in the signal handler path.
- If the exec'd image fails anyway, the IDE servers are still alive and get
  adopted the next time wpkd starts, just as after a crash. Nothing is lost
  beyond the board being down.
- File descriptors: Python makes fds non-inheritable by default, so only the
  ones step 4 marks get through. stdout and stderr (`log/wpkd.log` under
  `--detach`) are inherited as usual.

### 3. Lease across exec

`HomeLease` is keyed on (host, pid), and the pid doesn't change.

- Option (a): release the lease before the exec and acquire it again after.
  This leaves a small window where a wpkd on another host could take the
  home.
- Option (b), preferred: don't release it. In `HomeLease.acquire`, treat a
  live record with our own (host, pid) as ours and take it over, keeping
  `started`. Gate this on `WPK_RESTARTED` so a normal start never adopts a
  stale record that happens to carry its pid.

The refresher thread disappears with the exec, so the new image has to
re-acquire within the lease TTL. That's not a concern, since startup takes
seconds.

### 4. Listening sockets across exec (optional)

Without this step, the port is closed for the second or so the new image
takes to start, and browsers just retry. With it, there's no gap.

- Before the exec, `os.set_inheritable(fd, True)` on each bound listener
  (loopback, the unix socket, tailnet sockets, and the network/TLS one). Pass
  `WPK_LISTEN_FDS` as JSON: `[{"kind": "loopback", "fd": 5, "addr": ...}]`.
- In `Board.run`, when `WPK_LISTEN_FDS` matches the kind and address it was
  about to bind, wrap the fd with `socket.socket(fileno=fd)` instead of
  calling `_bind` / `_bind_unix`. Close any fd it doesn't use.
- uvicorn must stop *accepting* in the old image without closing the
  sockets. Check that `should_exit` leaves a socket handed in through
  `sockets=` open, or dup the fds before shutdown.
- Tailnet listeners are re-bound by `_tailnet`'s watch loop anyway, so it's
  fine to leave them out of the first cut.

Do this last, and only if the gap turns out to matter in practice.

### 5. Adopt IDE servers at startup

Today adoption is lazy: it only happens on the first `/ide/<key>/` request. A
server whose tab was closed during the restart is then never adopted, gets no
idle loop, and runs until someone opens it again.

- At startup (every start, not just restarts, so crash leftovers are covered
  too), scan `$WPK_HOME/ide/servers/*/serve.pid` and call `ensure()`, or just
  `_adopt()` plus starting the idle loop, for each live one. Respect
  `max_servers`.
- A `serve.pid` whose process is dead is removed (along with its socket),
  and its open `launches.jsonl` entry gets `ended`.
- The idle clock starts at adoption time. That's acceptable: at worst one
  extra `idle_minutes` of uptime.

### 6. Forward tokens across exec

`ide_forward.TOKENS` is memory-only, so after a restart a forwarded
localhost link opened in the IDE would return 404.

- In restart mode, write `TOKENS.by_token` to
  `$WPK_HOME/ide/fwd-tokens.json` (mode 0600, written atomically) holding
  key, port, identity, issued and used.
- When `WPK_RESTARTED` is set, load the file into `TOKENS`, drop expired
  entries, and unlink it. A normal start ignores and deletes any leftover
  file, so tokens never outlive a real stop.

### 7. CLI, systemd, docs

- `wpk serve --restart [--force]`: write the request file, signal, then wait
  as in "Trigger". While steps are running, print progress. Exit status 0
  means the new image is up; anything else prints where the log is.
- Board: a "Restart server" action (admin only) next to wherever stop lives
  now, if anywhere. It's optional.
- Add `ExecReload=/bin/kill -USR2 $MAINPID` to the unit in `server.md` §5,
  with a note that `reload` keeps IDEs while `restart` / `stop` don't.
  Don't change `KillMode`.
- Docs:
  - `server.md`: restart vs stop.
  - `vscode-plan.md` §"stop with the board": say a restart keeps the IDEs.
  - `dash-tasks.md`: shells are still lost on a restart.
  - `long-running.md` / `sched-guide.md`: what a restart does to running
    steps, depending on the step 1 decision.

### 8. Tests

Use `tests/fake_ide.py` as the stand-in server.

- A restart with a fake IDE running: the same pid is still alive afterwards,
  `serve.pid` and `serve.sock` are kept, and a request through `/ide/<key>/`
  after the restart reaches the same process with the same `launch_id`.
- A stop with a fake IDE running: it's killed, as today, so the existing test
  must keep passing.
- Startup adoption: a live leftover is adopted and gets an idle loop; a dead
  leftover is cleaned up and its launch gets `ended`.
- A failed preflight: SIGUSR2 with a broken import (monkeypatch the preflight
  command) leaves the old image serving.
- Runner: a restart with a running (fake) step waits for it, then execs.
  With `--force` it doesn't wait, and the step is either adopted or recorded
  as a lost attempt that doesn't count, depending on step 0. A SIGUSR2 with
  no request file waits.
- Lease: an own-pid record is adopted only with `WPK_RESTARTED` set.
- Forward tokens: they survive a restart and are dropped on a stop.
- Exec itself: test it end to end in a subprocess that runs a real
  `wpk serve` on a temp home and port. Send SIGUSR2, check that the pid stays
  the same and the state file's `started` moves forward. Keep it to one slow
  test.

## Not in scope (possible follow-ups)

- **Browser shells.** Their pty masters are in wpkd. They could go across the
  exec as inherited fds, using the same mechanism as step 4 plus a small
  pid/fd table, and be re-adopted in `Shells`. That's cheap once step 4
  exists. The tmux / `wpk _hold` design (`product.md` §8) is the long-term
  answer for surviving a crash.
- **Studio agents.** Check whether their I/O goes through pipes held by wpkd.
  If it does, they can't survive without a redesign.
- **Surviving a crash or a real stop.** Moving IDE servers out of wpkd's
  cgroup (`systemd-run --user --scope`) or giving them their own supervisor
  would also protect them from `systemctl restart`, an OOM kill and so on.
  That needs a reaper for servers that sit idle while no wpkd is running.
