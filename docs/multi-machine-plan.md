# Multi-machine wpk: assessment and plan

Source: `~/work-packet.md`. Started 2026-11-07. Status: **Phases 1 and 2 done; Phase 3 never resumed. No step has run on p5810. See §7 (2026-12-05) for why.**

## 1. Assessment

The packet asks for three things: SLURM for running jobs, a shared NFS disk,
and browser access over tailscale. The "SLURM back-end" the packet mentions
is the wpk one, and **wpk already has it**:

| Packet item | State in the code |
|---|---|
| SLURM back-end | Done: `sched/backends/slurm.py` (`sbatch --wrap`, `squeue`/`sacct`, `scancel`), tested against `tests/fakebatch/` |
| 2/4/8-core job profiles | Done: `[sched.sizes.<name>]` takes `cpus` and `mem` (`sched/config.py:41-92`), and the back-end turns them into `-c` and `--mem` |
| Shared disk | wpk's default mode needs one: packets at the same path on every node (`docs/scheduler.md` §7.1, `docs/distributed.md` §2) |
| Browser from anywhere on the tailnet | Done: the `tailnet` listener, `auth="tailscale"`, Let's Encrypt certs (`docs/server.md`) |
| wpkd proxies traffic to jobs | Mostly done. Step output reaches the board through the shared FS. Browser shells are PTYs on wpkd's host. Web VS Code jobs on other nodes are proxied over pinned mTLS, and so are their forwarded ports |

**Known gap:** a step on another node can't reach the DFM event socket
(`docs/dfm-events.md:241,268`). Testing may turn up other places that only
work on one host.

So the work is mainly setting up the machines, plus wpk config and testing.

### Hosts (checked 2026-11-07)

| | a9550 | p5810 |
|---|---|---|
| Roles | slurmctld, slurmd, NFS server, wpkd | slurmd, NFS client |
| CPU | Ryzen 9 9950X, 16C/32T | Xeon E5-2690 v4, 14C/28T |
| RAM | 60 GB (docker and ollama also running) | 60 GB |
| OS | Ubuntu 24.04, **slurm 23.11** in apt | Ubuntu **26.04**, **slurm 25.11** in apt |
| Python | 3.12 | 3.14 |
| LAN | 192.168.10.212 | 192.168.10.180 |
| Disk for /packets | `sda`, a 7.3 TB HDD in `data-vg` (`/repos` and `/srv` use 2 TB of it) | — |
| User | uid/gid 1000 on both hosts. Both run chrony and are in sync | |
| `claude` | `/usr/local/bin/claude`, logged in | not installed |

## 2. Findings that shape the plan

1. **The apt Slurm versions can't work together.** a9550's 23.11 is four
   releases older than p5810's 25.11. Slurm needs slurmctld to be the newest
   component, and supports slurmd only a few releases older. Options:
   - **(a) Recommended:** build the same upstream release (25.11.x) from one
     tarball on each host, as `.deb`s with the `debian/` directory upstream
     ships. Then `apt-mark hold` them.
   - (b) Upgrade a9550 to 26.04. This disrupts a working machine.
   - (c) Use apt 25.11 on p5810 and build the same version only on a9550.
     Fewer builds, but the hosts end up with different packaging layouts.
2. **The Python versions differ (3.12 and 3.14),** so one venv on the shared
   disk won't run on both hosts. Put a standalone Python (made with uv) plus
   the wpk venv under `/packets/opt/`, so every node runs the same
   interpreter.
3. **Each node logs in to Claude separately.** Home directories aren't
   shared, so each host keeps its own `~/.claude`. That means p5810 needs
   `claude` installed and logged in once. It also avoids two hosts racing to
   refresh the same token.
4. **CPUs and memory.** Define the nodes with their real topology
   (`ThreadsPerCore=2`) and count a CPU as a hardware thread. That gives
   a9550 32 CPUs and p5810 28.
   - "4 GB per core" works out to 2 GB per thread.
   - p5810: `RealMemory` of about 56 GB.
   - a9550: about 44 GB, leaving room for wpkd, NFS, docker and ollama. Set
     that once you know what ollama needs.
   - The profiles then use even CPU counts, so a job never shares a physical
     core with another job.
5. **NFS runs over the LAN** (192.168.10.0/24) for throughput. SLURM and the
   board can use tailscale names, or LAN names in `/etc/hosts`; the LAN is
   simpler for SLURM.

## 3. Plan

Bring the system up one layer at a time and test each layer before starting
the next. Steps that need sudo go into scripts in `~/projects/work-packet/cluster/`
that you review and run. That folder is outside this repo because the scripts
contain LAN addresses. I don't have passwordless sudo.

### Phase 1: shared disk on /packets
- On a9550, make a 2 TB logical volume in `data-vg`, format it ext4, and
  mount it at `/export/packets`. Nothing uses that path directly.
- Export `/export/packets` with `nfs-kernel-server` to a9550 itself
  (192.168.10.212) and to p5810 (192.168.10.180), with `rw`, `sync`,
  `no_subtree_check`.
- **Every host, a9550 included, mounts `192.168.10.212:/export/packets` at
  `/packets`.** It uses NFSv4.2 with `hard` and systemd automount; a9550's
  own mount also waits for `nfs-server`.
  - All file locks then go through the NFS lock manager, so a lock taken on
    a9550 blocks one taken on p5810. A local `flock()` on the server would
    not conflict with an NFS client's lock.
  - Loopback NFS used to be able to deadlock under heavy memory pressure.
    Current kernels handle this, but keep a9550's SLURM `RealMemory` below
    physical RAM, which is already the plan.
- Layout:
  - `/packets/projects/…` for packet repositories.
  - `/packets/wpk-home` for `$WPK_HOME`.
  - `/packets/opt/{python,wpk-venv}` for the shared install.
- Test with `cluster/phase1-verify.sh`: reads, writes and ownership across
  hosts, and `flock` blocking in both directions.
- Check that no step on a compute node writes `index.db` or `history.db`
  (`history.connect()` is called at `cli.py:1494,1556`). `$WPK_HOME` is now
  on NFS for wpkd too, so its sqlite files are used over NFS. That's fine
  while only one host writes them, but watch for `database is locked` or
  corruption. If it turns up, move `index.db` and `history.db` to a local
  disk on a9550.

### Phase 2: SLURM
The scripts are in `cluster/`, with the config in `cluster/etc/`.
- **Version:** upstream Slurm 25.11.8, unpacked from
  `/packets/src/slurm-25.11.8.tar.bz2` (SHA1 `f653cf52…`, downloaded over
  HTTPS from schedmd.com; SchedMD didn't publish a checksum to compare
  against).
- **Steps:**
  1. `sudo phase2-builddeps.sh` on each host installs the build
     dependencies and munge.
  2. `phase2-build.sh` on each host, as the user, builds the debs on local
     disk and copies them to `/packets/opt/slurm/debs/<host>/`.
  3. `sudo phase2-install.sh` on **a9550 first**. It installs and holds the
     debs, creates the `slurm` user (uid 64030), and sets up MariaDB and
     slurmdbd, slurmctld and slurmd. It also leaves the munge key at
     `~/.munge.key.stage`.
  4. Copy that key file to p5810's home directory, then run
     `sudo phase2-install.sh` on p5810. It installs the key, deletes the
     staged copy, and starts slurmd with `--conf-server`.
- **Configless:** `slurm.conf` and `cgroup.conf` exist only on a9550; the
  other nodes fetch them from slurmctld, so adding a node is just
  `phase2-install.sh` plus a `NodeName=` line.
- **Accounting:** slurmdbd with MariaDB is **required**. After a job leaves
  the queue, wpk asks `sacct` how it ended (`slurm.py` `poll()`/`_acct()`).
  Without accounting, every finished job would be marked LOST.
- **The munge key is not passed through `/packets`.** NFS squashes root, so
  root on a node can't read a root-only file there.
- **Test:** `srun -c2`, `-c4` and `-c8` land on each node with
  `-w a9550`/`-w p5810`; memory limits are enforced; `scancel` and `sacct`
  work.

### NFS small-file speed (found 2026-11-07)
With the `sync` export, creating one file on `/packets` takes about 60 ms
when the HDD is idle and about 117 ms while another job writes to it. That
happens from both hosts. Unpacking the Slurm source (2,338 files) took over
2 minutes, against 0.5 s on local disk. Git checkouts and packet steps on
`/packets` will feel this.
- **Fix:** `cluster/phase1-async.sh` switches the export to `async`. The
  cost is that a9550 crashing or losing power can lose the last few seconds
  of writes. Re-running `phase1-a9550-server.sh` puts `sync` back.
- **Alternative:** keep `sync`, and have steps that write many files do so
  on local disk.

### Mixed host speeds and simulation (2026-11-07)
p5810 is about **2.7× slower** than a9550. The Slurm package build took 6 min
19 s on p5810 against 2 min 20 s on a9550; that's both per thread and for the
whole machine. Many steps run simulation under the Claude session, so steps
are CPU-bound too, not just waiting on the API.
- **`slurm.conf`:** `Weight=1` on a9550 and `Weight=10` on p5810, so a9550
  fills first. a9550 also has `Features=fast`, so a size can require it with
  `constraint = "fast"`.
- **Sizes:** the default sizes leave `constraint` out, so they spill onto
  p5810 when a9550 is full. Add `-fast` versions of them for work that must
  not run slowly.
- **Time limits:** set them so a step can take 2.7× as long on p5810.
- **Simulator threads:** with cgroup and affinity, `nproc` inside a job
  reports the job's CPUs. `make -j$(nproc)` and `verilator -j` therefore size
  themselves correctly; a hard-coded `-j` doesn't.
- **Memory:** simulation can use much more than 2 GB per thread, so the
  sizes' `mem` probably needs to go up. A job that goes over is killed as
  `OUT_OF_MEMORY`, which wpk treats as the step's own failure.
- **Scratch space:**
  - Simulator builds and waveforms create many files. On `/packets`, even
    with `async`, they cost a network round trip for each file.
  - Better to point build and wave directories at local disk per job (for
    example `$TMPDIR=/var/tmp/wpk-$SLURM_JOB_ID`, cleaned up at the end) and
    copy back what matters.
  - p5810's `/tmp` is a 31 GB **tmpfs**, so files written there take RAM;
    use `/var/tmp` on its SSD instead.
  - a9550's local root disk is 86% full, with 222 GB free.

### How a step gets the fast host (code survey, 2026-11-07)
A size with `constraint = "fast"` turns into `sbatch --constraint fast`, which
only a9550 satisfies. `queue.py:66-82` picks a step's size from the first of
these that is set:
1. The agent's own request for one step: `size:` in `.pending/memento.md`.
   It must be in the project's `sizes` list, set with
   `wpk set sizes=c2,c4,c4-fast,…`. The step prompt lists the allowed sizes
   with their `label` and `description`, which is how the agent can choose a
   fast size for a step that simulates.
2. The packet's size: `wpk size <packet> <size>`, the dashboard's "Set size"
   form, or the bulk picker on the packets list.
3. The project's size: `wpk size <project> <size>`.
4. `[sched] default_size`, which is `look` (1 CPU, 4G) if not set.

Gaps:
- There's no size picker in the start, launch or resume flow, and no
  `--size` option on `wpk run`.
- The "Set size" form shows bare size names, not their labels.

### Phase 3: wpk on SLURM (pilot beside the old server; decided 2026-11-07)
- The old server keeps running unchanged: `~/.work-packet`, port 7878, local
  backend, 35 projects mostly in `~/projects/packets/`.
- The pilot uses `WPK_HOME=/packets/wpk-home` (mode 700), port 7879, the SLURM
  backend, and projects under `/packets/projects/`. Packets move over a few at
  a time; when the pilot works, everything is cut over and the old server
  retired.
- **Shared install:** `/packets/opt/python` holds uv's standalone CPython
  3.12.12, `/packets/opt/wpk-venv` holds wpk[dash], and `/packets/opt/bin/uv`
  is uv itself. The same interpreter runs on both hosts.
  - wpk is installed **from the working tree, not in editable mode**, so it
    includes uncommitted changes. To pick up later changes:
    `/packets/opt/bin/uv pip install --python /packets/opt/wpk-venv/bin/python
    ~/projects/work-packet/work-packet[dash]`
    Running steps keep the old code until they next start.
    Install from the checkout itself, not a copy of the source (`git archive`,
    a scratch clone): `dash/vendor/` is gitignored build output, so a copy
    leaves it out and the desktop, terminal, drawing and chart pages lose their
    JavaScript. The 2026-12-11 reinstall did this; the desktop then stayed at
    "Connecting to the desktop…".
- **`/packets/wpk-home/config.toml`:**
  - The SLURM backend in partition `wpk`, with `[sched.ide] transport = "mtls"`.
  - `node_env` sets `WPK_HOME`, the shared venv and `claude` on `PATH`.
  - Sizes `c2` (the default), `c4`, `c8`, `c4-fast` and `c8-fast`, at 3 GB
    per CPU.
  - The `[[forge]]` entries are copied from the old config. They include the
    forge token, which is why the file is mode 600.
- **Checked:** `wpk doctor` is clean. `wpk sched doctor` sent a probe job
  (to a9550, by weight) and found the shared home, wpk and claude there, with
  clocks in agreement. A probe on p5810 found wpk and the home, but no
  `claude`.
- **`wpk sched doctor` also warns** that the board's 127.0.0.1 port is open
  to every user on the host, because the `slurm` system account now exists.
  That account can't log in. Phase 4 decides how the board listens.
- **Remaining:**
  - Install `claude` on p5810 and log in there; the login is interactive.
  - Choose the pilot packet or packets and move them to `/packets/projects/`.
  - Start the pilot server: `WPK_HOME=/packets/wpk-home wpk serve --detach`.
  - Run a step pinned to each host and check its output, status and finish on
    the board.
  - Make the server a systemd user unit.

### Phase 4: browser access
- **2026-11-07:** `[server] tailnet = true` is in both configs: the old one
  (`~/.work-packet/config.toml`, backed up first as `config.toml.bak.<timestamp>`)
  and the pilot's. **Neither server has been restarted**, so neither listens
  on the tailnet yet.
  - After a restart the URLs are `http://a9550.perch-char.ts.net:7878/` (old)
    and `:7879/` (pilot).
  - `allow` is empty, so only the node's owner gets in. `tls = "tailscale"`
    is left commented out.
- The old board's `/` returned 500 on 2026-11-07. The traceback is on the
  terminal running it (`pts/9`). It's probably the running code no longer
  matching the edited tree on disk, and a restart should clear it.
- **Test:** from a device off the LAN, open the board, a browser shell, and a
  web VS Code job on p5810 with a forwarded port.

### Phase 5: close the gaps, then add the third host
- Fix the DFM event socket so steps on other nodes can reach it, plus
  anything phases 3 and 4 turn up.
- Turn phases 1 to 3 into a checklist or a small playbook, then add the
  third host with it.

## 4. Decisions (2026-11-07)
- Slurm: (a), meaning upstream 25.11.x built on both hosts and held.
- `/packets`: a 2 TB logical volume in `data-vg`, ext4.
- a9550 keeps about 16 GB back; SLURM gets about 44 GB.

## 5. Status
- [x] Assessment and host survey (2026-11-07)
- [x] Phase 1 (2026-11-07): `/packets` is mounted over NFS on a9550 and p5810. `phase1-verify.sh` passes, including `flock` in both directions. Reads from p5810 run at 118 MB/s, the speed of the gigabit LAN
- [x] Phase 2 (2026-11-07): both nodes are idle in partition `wpk`. Jobs with 2, 4 and 8 CPUs run on each host, with `nproc` matching and whole cores pinned. A job over its memory is killed as `OUT_OF_MEMORY` on both hosts, now that swap is limited. Without `-w`, jobs go to a9550 first, and `--constraint=fast` lands on a9550. `sbatch`, `scancel` and `sacct` work. Log: `cluster/logs/phase2-verify.log`
- [ ] Phase 3: shared install and pilot config done; `claude` is installed on p5810 (2.1.319, `~/.local/bin`). Paused: see §6
- [ ] Phase 4 · [ ] 5

## 6. Where we stand (2026-11-07 evening; work paused for another task)

**The goal, restated:** from the board on **:7878**, send a session to another
server. The Phase 3 plan (a separate pilot server on :7879) doesn't do that,
and :7878 has no such option today.

**Why :7878 can't delegate:**
- A server has **one backend**. `[sched] backend` is set once per server, and
  `sched/dispatcher.py:70` builds that single backend. Nothing chooses a
  backend per packet or per launch.
- :7878 runs the local backend, with `~/.work-packet` and its packets in
  `~/projects/packets/` on a9550's local disk, where p5810 can't see them.
  Shared-disk mode needs packets at the same path on every node (`/packets`).
- There's no size picker when a step is started, launched or resumed (see
  "How a step gets the fast host" above). The host can be chosen only per
  packet or per project.

**Options:**
- **A (recommended):** switch :7878 itself to SLURM. Move its `WPK_HOME` and
  projects onto `/packets`, set `backend = "slurm"`, and skip the separate
  pilot. a9550 has `Weight=1`, so steps still run there by default, and the
  size decides when work goes to p5810. Also add a size that targets p5810
  (`Features=` on its `NodeName` line plus `constraint`, or
  `extra = ["-w", "p5810"]`) and a size picker in the launch flow. Together
  these give you the visible "run elsewhere" choice.
- **B:** a code change so one server can use both backends, with each size
  saying which backend it goes through. :7878 then keeps its local packets.
  This is more work, because the dispatcher assumes one backend. Packets sent
  to SLURM must still be on `/packets`.
- **C:** run on other hosts without a shared disk (`docs/distributed.md`).
  Not needed now that `/packets` exists.

**Not decided yet:** A or B.

**Review findings to carry into whichever option is chosen:**
- The NFS export is already **`async`** (`/etc/exports.d/packets.exports`),
  but Phase 1 above still says `sync`. Record that in §4.
- **Memory limits a9550 before CPUs do.** The sizes use 3 GB per CPU
  (finding 4 says 2 GB), and `RealMemory=45056` gives about 14 CPUs' worth. So
  a9550 takes at most 7 `c2` jobs before work spills onto p5810. Choose the
  per-CPU memory on purpose.
- **Time limits and per-job scratch space aren't set up.** The sizes have no
  `time`, and the partition has `MaxTime=INFINITE`. `slurm.conf` has no
  prolog, epilog or `job_container`. Consider `job_container/tmpfs` with
  `BasePath` under `/var/tmp`, and test it against anything that talks
  between processes through `/tmp`, such as the DFM socket.
- **DFM event socket:** keep packets that use DFM on a9550 (`-fast` sizes)
  until the gap is fixed.
- **The Phase 1 sqlite check is done.** Only `migrate` writes `index.db`
  (`migrate.py:481`). `history.db` is written by migrate and archived, and
  read by `wpk history` and `wpk stats`. Normal steps don't touch either.
  `history.db` uses WAL (`history.py:97`), which SQLite doesn't support across
  hosts, so don't run `wpk history` or `wpk stats` from a job on p5810.
- **A server run as a systemd user unit** needs `loginctl enable-linger`
  (sudo, so it goes in a `cluster/` script). It should run `wpk serve` in the
  foreground (`Type=simple`), with `WPK_HOME` and the venv set explicitly.
- **The old board's config already has `tailnet = true`,** so restarting
  :7878 (for example to clear its 500 error) also puts it on the tailnet.
- **Checked and fine:** the `uv pip install` reinstall command does replace
  the installed wpk with the working tree (checked with a dry run).

## 7. Why nothing runs on p5810 yet (assessed 2026-12-05)

Nothing has gone to p5810 since Phase 2. `squeue` is empty, and p5810 is
`IDLE` with load 0.00. Meanwhile a9550 is at load ~18 on 32 threads from
`wpk step` children of wpkd. Four things are wrong, in order of importance:

1. **The A/B decision in §6 was never made, so :7878 still runs the local
   backend.** `~/.work-packet/config.toml` has no `[sched]` section, so wpkd
   (pid 62110) runs every step as its own child process on a9550. The packets
   did move to `/packets` (live runs are under `/packets/psstools/...`,
   `/packets/featherweight-ip/...`), but nothing submits them to SLURM. This
   is the main cause: even with everything else fixed, no work would leave
   a9550.
2. **a9550's NFS server has been down since the 2026-11-30 reboot.**
   `nfs-server.service` is enabled but `inactive (dead)`, with no journal
   entries this boot. Its generated drop-in has `RequiresMountsFor=/export/packets`,
   and `/export/packets` wasn't mounted until 18:29, about 37 minutes after
   boot. So nfs-server was skipped at boot and never started afterward. On
   p5810, `packets.mount` loops on "Mounting timed out" and port 2049 refuses
   connections. Fix now: `sudo systemctl start nfs-server`. Fix for good: find
   out why the `data-vg` ext4 mount is late at boot (fsck? device timing?),
   or add a `Wants=`/`After=` ordering so nfs-server starts once the mount
   comes up. Put that fix in a `cluster/` script.
3. **The shared wpk install is a month old.** `/packets/opt/wpk-venv` was
   installed on 2026-11-07, and the board has changed a lot since then. A
   job on either node would run the old `wpk step`. Reinstall it from the
   working tree (§6, "Checked and fine") as part of the switch, and reinstall
   it after every upgrade.
4. **Project venvs can't run on p5810.** Each packet's ivpm venv is built
   against a9550's interpreter. For example, `pssc-debug/packages/python/bin/python`
   points to `/usr/bin/python3.12`, and p5810 only has `/usr/bin/python3.14`.
   A step on p5810 would get past `wpk step` and `claude`, and then fail as
   soon as it ran the project's Python, tests or `dfm`. Finding 2 in §2
   solved this for wpk's own venv but not for project venvs. Options:
   - install python3.12 on p5810 at `/usr/bin/python3.12` (deadsnakes, or a
     uv-managed build symlinked there). This is the cheapest fix and keeps
     ivpm unchanged.
   - have ivpm build project venvs from `/packets/opt/python`.
   Also check p5810 for the EDA tools the packets use (verilator, iverilog
   and others). Neither host has them on `PATH` from a plain ssh shell, so
   check how the steps get them.

Not yet checked: what `wpk step` on a node reads from `WPK_HOME`. Option A
moves `WPK_HOME` onto `/packets`. If `WPK_HOME` stays in `~/.work-packet` on
a9550, a step on p5810 can't see it. Also not checked: `node_env` needs to put
`~/.local/bin` (where `claude` lives on p5810) and `/packets/opt/wpk-venv/bin`
on `PATH`.

**Recommended order:** (2) start nfs-server and make that survive a reboot,
then (4) put python3.12 on p5810, then choose Option A and switch :7878 to
`backend = "slurm"` with a refreshed (3), then run one pinned pilot step on
p5810 (`extra = ["-w", "p5810"]` size) before letting the scheduler spill
work there.
