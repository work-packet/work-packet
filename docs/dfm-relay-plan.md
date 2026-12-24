# DFM events through the step runner

Written 2026-12-05. Status: **steps 1–4 built and checked across hosts (uncommitted).**

## Status

- [x] 1. Local sink and step file: `src/work_packet/dfmrelay.py`, started and
  stopped around the model in `executor._run`.
- [x] 2. Channel: `src/work_packet/dash/channel.py`, started by wpkd after the
  collector (`[server] channel = true`, `channel_port = 0`), published in
  `server.json` as `"channel": "host:port"`. Offsets per stream in
  `runs/dfm/relay/<key>.off`; seq dedup in `events._Conn.take`; spool kind
  `dfm` for the tail.
- [x] 3. Direct path: steps get the runner's socket instead of wpkd's (on every
  host). Not done, on purpose: stripping `DFM_EVENT_*` from the `sbatch`
  environment. The runner rewrites the step's env anyway, and stripping would
  cost IDE jobs on a9550 their terminals' events.
- [x] 4. `cluster/it7-dfm-relay.sh`: PASS. Live 0.55 s after p5810 emitted;
  the journal equals the step file; nothing spooled. Log:
  `cluster/logs/it7-dfm-relay.log`.
- Tests: `tests/test_dfm_relay.py` (9), including a wpkd restart mid-run (the rest
  arrives once), an unknown client certificate (refused, then the spool), and a
  real `executor.step`.
- Found on the way: `asyncio.start_server(host=None, port=0)` binds IPv4 and
  IPv6 on *different* random ports; the channel binds one dual-stack socket.
- Not yet: wpkd isn't running, so the live board hasn't carried a real step's
  run. That's the first thing to look at in the 7.5 pilot. The firewall
  passed a random port from p5810 to a9550; set `channel_port` if one
  is added.

- As built, where it differs from the design below:
  - `server.json` `channel` is just `"host:port"`. The job pins wpkd through
    the published `$WPK_HOME/channel/server.crt`, not a fingerprint field.
  - `local_dir` stays in `sched/ide_job.py`, with a `prefix` argument. The
    socket is `<dir>/s`.
  - Resume needs no ack range in the spool: wpkd keeps its own offset per
    stream, so spool kind `dfm` carries just `{key, file}`.
  - wpkd still exports its own socket to its own children (terminals,
    shells). Steps replace it with the runner's.
  - The channel also drops any connection that doesn't send a hello within 10 s.

## Decisions taken
- Q1: no NFS tailing stopgap.
- Q2: one client key per home (`$WPK_HOME/channel/client.*`); wpkd's server
  key is in `[home] state_dir`/channel, off NFS.

## Why

Today wpkd listens on `$WPK_HOME/events/events.sock` and puts
`DFM_EVENT_SINK=unix:<that>` in its own environment (`dash/server.py:496`,
`dash/events.py:69`). Steps inherit it: under SLURM, `sbatch` exports wpkd's
whole environment (`sched/backends/slurm.py:90`). On another host the socket
file is visible over NFS, but nothing listens there. DFM connects once
(0.2 s), fails, and quietly drops every event for the run
(`dv_flow/mgr/event_sink.py:199`). That is the known gap in
`docs/dfm-events.md` open question 4.

The fix is to send events through the runner:

```
dfm ──unix──▶ wpk step (runner, same node) ──socket──▶ wpkd ──▶ runs/dfm/<sid>.jsonl ──▶ board
                      │
                      └──▶ steps/NNNN/dfm-events.jsonl   (the record, and the resend buffer)
```

DFM stays unchanged and talks only to a local socket. The runner is the one
process that knows the packet, step, attempt, host and SLURM job. It is also
the first slice of the job ↔ wpkd channel in `docs/distributed.md` §8, which
the leases, credentials and IDE endpoint need later.

## Design

### 1. The runner's local sink (`wpk step`)

- `executor._run` starts a relay right after it builds the child env
  (`executor.py:981`) and before `hooks.start()`. It stops in the same
  `finally` as `hooks.stop()` (:1033), so it also covers the nudge turn. It
  must be listening before claude starts, because DFM never reconnects.
- Socket: `<local_dir>/dfm-<attempt>.sock`, where `local_dir` is
  `sched/ide_job.local_dir()`, moved to `fsutil`. That is node-local, 0700,
  short enough for `sun_path`, and never on NFS.
- Child env: remove every sink that isn't the runner's (wpkd's `unix:` path,
  via `events.unexport_env`) and add `unix:<local sock>`. Keep
  `DFM_EVENT_CTX=WPK_*`. Removing wpkd's sink matters on a9550 too. Otherwise
  DFM would also connect straight to wpkd, and the collector's first-peer rule
  (`events.py:203`) would leave the two streams fighting over one sid.
- Each line is checked as `_Conn.take` checks it (`v`, `src`, `sid`, and the
  owner from `SO_PEERCRED`), then appended to `steps/NNNN/dfm-events.jsonl`.
  The runner adds its own `src:"wpk"` lines: `conn.open` (peer pid, host,
  `SLURM_JOB_ID`) and `conn.close` (why). It writes `conn.close(why="step
  ended")` for any sid still open when the step ends; a leftover background
  `dfm` gets a broken pipe.

### 2. The channel: runner → wpkd

- **wpkd** listens on TCP with TLS 1.3, with certificates pinned both ways
  (`sched/ide_tls.py`, roles reversed from the IDE relay). The address and
  wpkd's certificate fingerprint go into `server.json` as
  `"channel": {"addr": "a9550:<port>", "fingerprint": ...}`.
- **Client identity:** one client key per home for now, at
  `$WPK_HOME/channel/client.{key,crt}` (0600), read by the job.
  `distributed.md` §8 later replaces it with a per-job certificate in the
  step bundle.
- **Protocol:** line-delimited JSON. The first line is a hello:
  `{"hello": 1, "wpid", "step", "attempt", "host", "job"}`. After that come
  the DFM lines exactly as DFM sent them, with the runner's `wpk` lines
  mixed in. wpkd acks periodically with the byte offset into the step's
  `dfm-events.jsonl`, so a reconnecting runner resends from the last ack.
- **wpkd side:** each connection feeds the existing `_Conn.take` path, so
  `runs/dfm/<sid>.jsonl`, `dfmrun` and the pages stay as they are. One
  addition: dedup on `(sid, seq)`, because resends after a reconnect would
  otherwise double markers in the fold.
- **Unreachable or restarting wpkd:** the runner keeps appending to the step
  file, reconnects with backoff (1 s up to 30 s), and resends from the ack.
  When the step ends with a tail still unsent, the runner hands it to wpkd
  through the spool: `spool.put("dfm", {"file", "from"})`, a new kind, which
  wpkd ingests by reading that range of the step file. Nothing is lost while
  the step directory exists.

### 3. Removing the direct path

- wpkd stops exporting `DFM_EVENT_SINK` into its own environment for steps.
  Step jobs of every backend (local, slurm, lsf) get events only through the
  runner.
- `events.sock` stays for `dfm` run by hand in a shell that sets the sink
  itself (`docs/dfm-events.md` §5). That is a9550 only, as now.
- `dispatcher` / `slurm.py` strip `DFM_EVENT_*` from the environment passed
  to `sbatch`/`bsub`, so nothing stale leaks into a job.

## Steps

1. **Local sink and step file.** Build the relay in `wpk step`, the env
   rewrite, and `steps/NNNN/dfm-events.jsonl`. Until step 2 lands, wpkd picks
   finished files up through the spool, and live view keeps the direct socket
   on a9550 only. Tests: a fake DFM client against the relay; env rewrite;
   `conn.close` at step end.
2. **Channel.** Add the wpkd TLS listener and `server.json` `channel`, the
   runner client with hello, ack and resend, and `(sid, seq)` dedup in
   `_Conn.take`. Tests: kill and restart wpkd mid-run, then no loss and no
   duplicates; a wrong certificate is refused.
3. **Drop the direct export.** Remove wpkd's export and strip the sbatch env.
   Update `docs/dfm-events.md` (transport section, open question 4 closed)
   and `docs/distributed.md` §8 (channel phase 1 done).
4. **Cross-host check.** A `cluster/it7-dfm-relay.sh` step on `c2-p5810`
   that runs a small `dfm run`: the board shows it live, and the step file
   and `runs/dfm/<sid>.jsonl` match.

## Questions

- **Q1. Live view before the channel exists.** Should step 1 also tail the
  step file into `runs/dfm/` over NFS (works today, a few seconds' delay from
  attribute caching), or wait for step 2? Recommended: wait. It's throwaway
  work.
- **Q2. Client key per home or per job now.** Recommended: per home. Per-job
  certificates need the step bundle, which is a larger piece of work.
