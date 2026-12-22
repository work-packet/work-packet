# Distributed packets: running on SLURM without a shared file system

Status: design, not started. Written 2026-11-05.

## 1. Goal

Run packet sessions on a SLURM cluster **without NFS** (or any file system
shared between wpkd's host and the compute nodes). A packet's working copy
lives on the compute node that runs it; a new session goes where the data
is when that node has room, and otherwise the packet moves to a node that
does.

Assumed: each node keeps a local folder between jobs (not the job's
`$TMPDIR`, and not wiped by the epilog).

Not goals: a distributed file system; node-to-node transfers (§6.3);
dropping the shared-file-system mode, which stays supported (§9).

## 2. What assumes a shared file system today

Everything. The docs say so (`scheduler.md:335-337`: "The packets on a
shared file system, at the same path on wpkd's host and on every node";
`sched-guide.md:125`), and the code depends on it:

| Where | What it assumes |
|---|---|
| `sched/backends/slurm.py` `node_command` | the job runs `wpk step <absolute path on wpkd's host>` |
| `executor.py` (`registry.resolve`, settings, `requests/`, `credentials/`) | the step reads `$WPK_HOME` on the node |
| `executor.py` step dirs, `_wake_parent`, `children/` | the step writes the packet in place and touches its parent |
| `livecard.py`, `docs.py` | the step writes `$WPK_HOME/locks/` and `$WPK_HOME/docs/` |
| `scheduler.md:500-503`, the dispatcher | wpkd learns a step's result by re-reading the packet dir and the job log under `$WPK_HOME/sched/jobs/` |
| `lease.py` | `.lease` lives in the packet; wpkd frees it on batch backends |
| `dash/data.py:92, :633` | the dashboard lists `steps/` and loads status straight from packet dirs |
| `sched/ide.py`, `ide_job.py`, `ide_relay.py` | IDE jobs publish `endpoint`, `server.crt`, `fingerprint` under `$WPK_HOME/ide/servers/` |
| `dfm-events.md:241, :268` | the DFM event socket is not reachable from a remote step (already deferred) |

Much of the needed vocabulary is designed but not built: the data tiers
(`packet-format.md:212-218`: core / record / derived), "travel what can't be
rebuilt" (`packet-shapes.md:172-176`), export/import and dehydrate
(`packet-format.md:289-294`, `packet-shapes.md:120-122`), a per-packet
`host` in `.bind.toml` (`packet-shapes.md:266-275`), and the
upload/download runner (`packet-shapes.md:426`). This design builds on those.

## 3. The model

```
            wpkd's host                                   compute node
 ┌──────────────────────────────┐              ┌──────────────────────────────────┐
 │ wpkd ─ dashboard              │◄── channel ──│ session job (wpk step …)          │
 │ store: frozen packets         │   (job dials │ node folder:                      │
 │   (core + record, by          │    out, mTLS)│   packets/<id>/  working copy     │
 │    checkpoint number)         │              │     + derived (rundir, builds)    │
 │ node map: who holds what      │              │   ivpm cache (shared by packets)  │
 └──────────────────────────────┘              └──────────────────────────────────┘
```

- **The store** (on wpkd's host, or a storage host it reaches) is the durable
  home: each packet's frozen form, the `core` and `record` tiers, with a
  monotonically increasing **checkpoint number**. It is the only source of
  truth for "which copy is current".
- **The node folder** holds working copies (thawed core + record + derived)
  and an **IVPM package cache** shared across packets.
- **The channel** is one connection per job, opened by the job to wpkd (nodes
  can usually reach the login node; the reverse is often blocked), with
  mutually pinned TLS as in the IDE transport (`sched/ide_tls.py`).
- **wpkd** keeps the node map and decides placement. Placement is a bias, not a
  guarantee: the job itself checks what it holds (§5).

## 4. Data: what travels, what is rebuilt

| Tier | Examples | Travels | On thaw |
|---|---|---|---|
| core | `*.wp.md`, `status.md`, `memento.md`, `journal.jsonl`, `state/`, project/identity files, work-tree changes that are not elsewhere | always | unpacked |
| record | `steps/NNNN/` (`meta.json`, `transcript.jsonl`, `stderr.log`), session-monitor records | always (it feeds the dashboard) | unpacked |
| derived | IVPM `packages/`, DFM `rundir/`, builds, waves, coverage, venvs | never | rebuilt: `ivpm update` (from the node's package cache), DFM rebuilds its rundir |

Packets are not tied to git: the work tree's irreplaceable files are core
data by content, whatever holds them. An unknown path is derived by default
(`packet-format.md`), so a packet's spec must name anything that cannot be
rebuilt. A **thaw recipe** per packet (or per project) lists the restore
operations (`ivpm update`, DFM steps); its default is the two above.

## 5. Lifecycle

### 5.1 Checkpoint (after every step)

The job sends the step's new core and record data to wpkd over the channel;
wpkd stores it and bumps the checkpoint number. Core and record grow mostly
by appending, so this is small. The same records are the reporting stream
(§7). If the channel is down, the job buffers to the node folder and
re-sends; records carry `(packet, checkpoint, seq)`, so duplicates are
harmless.

A node that dies mid-step loses that step, as today (`--lost` retries it).

### 5.2 Freeze (end of session)

Nothing to copy: every step already checkpointed. The node marks its copy
idle at checkpoint N and reports that, plus its inventory, to wpkd.

### 5.3 Thaw (start of session)

The job is told the packet and its current checkpoint N, then:

1. **Warm**: the node holds the packet at N → resume in place; check the
   derived tier is still there (cheap), rebuild what is missing.
2. **Cold or stale**: missing, or older than N (it moved away and back), or
   wiped by an admin → fetch the frozen form from wpkd, unpack, run the thaw
   recipe.

Because the job decides, a stale node map costs one thaw, never correctness.

### 5.4 One live copy

A packet has at most one running session. Old copies left on other nodes
are behind on checkpoint number, so they are never resumed; they are evicted.

## 6. Placement and the node folder

### 6.1 Placement (wpkd)

For a new session:

1. A node with this packet at checkpoint N and a free slot → submit pinned
   (`-w <node>`).
2. Else a node with a free slot, preferring one whose IVPM cache covers the
   packet's packages → pinned, and the job thaws.
3. Else no free slot anywhere → submit unpinned; the job resolves warm or cold
   at start.

Free slots come from `sinfo -N -o "%N %C"` (allocated/idle/other/total CPUs
per node), against the job's size. A pinned job that has not started within
`[sched.dist] pin_wait` (default a few minutes) is cancelled and resubmitted
unpinned, so packets do not queue behind one busy node while others idle.

IDE sessions use the same rule: the editor must run where the packet is.

### 6.2 The node map

`{node: {packet: checkpoint, last_used}, ivpm: [package keys]}`, updated from
job reports (start, freeze, eviction). Nothing runs on a node between jobs,
so the map may be stale; §5.3 makes that safe.

### 6.3 Eviction

A node copy may be deleted only when its checkpoint equals the store's
(always true for an idle copy, given per-step checkpoints). Jobs evict least
recently used idle copies when the folder passes `[sched.dist] node_quota`,
and report it. The IVPM cache has its own quota.

Moving a packet is always store → node, never node → node: the source may be
busy or down, and only the frozen form needs to travel. If real packets turn
out to carry large irreplaceable work trees, a direct copy becomes worth
adding.

## 7. Metrics and the dashboard

Capture moves with the session; reporting stays central.

- The job writes full detail into the packet (it travels in the record tier).
- The checkpoint stream gives wpkd everything the dashboard shows: step
  start/end, cost, tokens, state, needs-you. wpkd keeps it in the store and in
  `history.db`.
- `dash/data.py` reads the store's copy instead of packet dirs. Run views read
  the record tier from the store; a frozen packet looks the same as a live one.

This is the largest single change, and it also helps the shared-FS mode
(one path for live and archived runs, as `history.py` already argues: "the
archives are the truth").

## 8. The step bundle and the channel

- `wpk step` stops reading `$WPK_HOME` on the node. The job gets a **step
  bundle**: resolved config, project settings, pending requests, the thaw
  recipe. Small, sent with the job (or fetched over the channel at start).
- **Credentials** come over the channel at start and stay in memory or a 0600
  file in the job's private dir; never in the node folder.
- Leases, parent wakes and `children/` become requests to wpkd.
- IDE `endpoint` / `server.crt` / `fingerprint` go over the channel instead of
  files (`ide_job.py`, `ide_relay.py`).
- The channel: TLS 1.3, both certificates pinned (`ide_tls.py`); wpkd's
  certificate and a per-job client certificate are in the bundle. One
  connection per job, line-delimited JSON messages.
  - First slice built 2026-12-05 for shared-file-system mode
    (`docs/dfm-relay-plan.md`). `dash/channel.py` (wpkd) and `dfmrelay.py`
    (`wpk step`) carry a step's DFM events, with a hello, sync/ack offsets and
    resend. The client key is still one per home in `$WPK_HOME/channel`, not
    one per job in the bundle.

## 9. Shared-file-system mode

`[sched] storage = "shared" | "store"`. `shared` (the default, today's
behaviour): the store *is* the packet folder; checkpoint and thaw do nothing;
the channel is still used for reporting once it exists, so both modes share
one dashboard path.

## 10. Phases

### Phase 0: measure (before building)

On a real DFM project: time a cold thaw on a node (store transfer, `ivpm
update` against a warm and a cold package cache, rundir rebuild), and the
size of core + record after a typical session. If a cold thaw is seconds,
phase 2 is optional.

### Phase 1: no NFS, no placement

Every session runs wherever SLURM puts it; warm copies are reused when SLURM
happens to pick the same node.

- [ ] 1.1 Tier every packet path in the spec; `wpk freeze <packet>` /
      `wpk thaw <archive>` locally (export/import, `packet-format.md:289-294`)
- [ ] 1.2 Checkpoint numbers and the store on wpkd's host
- [ ] 1.3 The channel: job → wpkd, pinned TLS, buffering and resend
- [ ] 1.4 Step bundle; `wpk step --bundle`; credentials over the channel
- [ ] 1.5 Checkpoint after each step; the job's warm/cold check at start; thaw recipe
- [ ] 1.6 Leases, parent wakes, `children/` through wpkd
- [ ] 1.7 Dashboard reads the store (`dash/data.py`), both storage modes
- [ ] 1.8 IDE jobs: publish over the channel; open where the packet is
- [ ] 1.9 `wpk sched doctor` for `storage = "store"`: node folder writable and
      persistent, channel reachable from a node, IVPM cache present

### Phase 2: placement

- [ ] 2.1 Node map from job reports
- [ ] 2.2 `sinfo` free-slot reader; pinned submit with `pin_wait` fallback
- [ ] 2.3 IVPM-cache-aware choice of a cold node
- [ ] 2.4 Eviction with `node_quota`; inventory reports

## 11. Open questions

1. Where the store lives when wpkd's host is small: wpkd's home, or a storage
   host wpkd reaches over ssh?
2. Can compute nodes reach the model API directly, or only through a gateway
   on the login node (`scheduler-plan.md:595`)? Independent of this design,
   but the same network survey.
3. Large irreplaceable work trees: do real packets have them? (Decides
   whether node-to-node copies are ever needed.)
4. DFM sub-jobs started by a step: they run on other nodes and need the
   rundir. With no shared disk, does DFM stage its own inputs, or must
   sub-jobs stay on the session's node?
5. Is `sinfo` free-CPU data good enough, or do sites with partitions,
   reservations and features need `--test-only` probes?

## Status

Design written; nothing built. Next: phase 0 measurements.
