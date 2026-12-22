# Running steps on p5810: bring-up instructions

Written 2026-12-05. Background and diagnosis: `docs/multi-machine-plan.md` §6–§7.
This file says what to do. Steps marked **(sudo)** need root; run them
yourself, or put them in a script under `~/projects/work-packet/cluster/`.

Status:
- [ ] 1. NFS server back up
- [ ] 2. NFS server starts on its own after a reboot
- [ ] 3. Python 3.12 on p5810
- [ ] 4. Shared wpk install refreshed
- [ ] 5. `WPK_HOME` at the same path on both hosts
- [ ] 6. :7878 switched to the SLURM backend
- [ ] 7. Pilot step pinned to p5810
- [ ] 8. Let work spill over to p5810

---

## 1. Bring the NFS server back up (a9550, sudo)

```sh
sudo systemctl start nfs-server
sudo exportfs -v                     # /export/packets should be listed
```

Check from p5810:

```sh
ssh p5810 'ls /packets | head -3'    # lists projects; no "No such device"
ssh p5810 'findmnt /packets'         # FSTYPE nfs4
```

If p5810 still shows `No such device`, restart its automount:
`ssh -t p5810 sudo systemctl restart packets.automount`.

## 2. Make it survive a reboot (a9550, sudo)

At the 2026-11-30 boot, `/export/packets` came up about 37 minutes late (at
18:29, after booting at 17:52). nfs-server has `RequiresMountsFor=/export/packets`,
so it was skipped at boot and never retried.

1. Find out why the mount was late:
   ```sh
   journalctl -b -1 -u 'export-packets.mount' -u 'systemd-fsck@*' --no-pager | tail -30
   ```
   (Use `-b -1` only after the next reboot. For the current boot, use `-b`.)
   A long fsck or a device timeout on `sda` are the likely causes.
2. Whatever the cause, have nfs-server start once the mount is up:
   ```sh
   sudo systemctl edit nfs-server
   ```
   and add:
   ```ini
   [Unit]
   After=export-packets.mount
   BindsTo=export-packets.mount
   [Install]
   WantedBy=export-packets.mount
   ```
   then run `sudo systemctl daemon-reload && sudo systemctl reenable nfs-server`.
3. Test it now, not at the next unplanned reboot:
   `sudo reboot`, then check `systemctl is-active nfs-server` on a9550 and
   `ls /packets` on p5810.

## 3. Put Python 3.12 on p5810 (p5810, sudo)

Project venvs (built by ivpm on a9550) link to `/usr/bin/python3.12`. p5810
(Ubuntu 26.04) has only 3.14. Point that path at the shared standalone build
that already exists:

```sh
ssh -t p5810 'sudo ln -s /packets/opt/python/cpython-3.12.12-linux-x86_64-gnu/bin/python3.12 /usr/bin/python3.12'
```

Check it with a real project venv:

```sh
ssh p5810 '/packets/psstools/pssc-debug/packages/python/bin/python -c "import sys; print(sys.version)"'
ssh p5810 'cd /packets/psstools/pssc-debug && packages/python/bin/python -m pytest --co -q 2>&1 | tail -3'
```

Notes:
- 3.12.12 against venvs built on 3.12.3 is fine: same minor version, same ABI.
- The symlink needs `/packets` mounted, which is true of everything on p5810
  anyway.
- If the projects use EDA tools (verilator, iverilog and others) from
  somewhere other than their own `packages/`, check that p5810 can see them
  too: `ssh p5810 'cd /packets/<proj> && <tool> --version'`.

## 4. Refresh the shared wpk install (a9550)

`/packets/opt/wpk-venv` dates from 2026-11-07. Reinstall it from the working
tree (not editable, so uncommitted changes are included):

```sh
/packets/opt/bin/uv pip install --python /packets/opt/wpk-venv/bin/python \
    ~/projects/work-packet/work-packet[dash]
ssh p5810 '/packets/opt/wpk-venv/bin/wpk --version'
```

Repeat this after every wpk change you want the jobs to pick up. Running
steps keep the old code until they next start.

## 5. Make `WPK_HOME` visible at the same path on both hosts (a9550 + p5810)

The board's home is `~/.work-packet`, on a9550's local disk. A step on p5810
needs to see it at the same path. The least disruptive approach is to move it
onto `/packets` and symlink it back, on both hosts, so every recorded path stays
valid:

```sh
# a9550: stop the board first. This also stops its locally running steps,
# so wait until nothing important is running.
wpk serve --stop
cp -a ~/.work-packet ~/.work-packet.bak.$(date +%Y%m%d)
mv ~/.work-packet /packets/wpk-home-main
ln -s /packets/wpk-home-main ~/.work-packet

# p5810
ssh p5810 'test -e ~/.work-packet && echo EXISTS || ln -s /packets/wpk-home-main ~/.work-packet'
```

(If p5810 already has a `~/.work-packet`, look at it before replacing it.)

Caveats:
- `index.db` and `history.db` are SQLite. On a9550 they're still on local
  disk, because `/packets` is a bind mount there, so the board is unaffected.
  Steps don't write them. Don't run `wpk history` or `wpk stats` on p5810
  (`history.db` uses WAL, which doesn't work over NFS).
- `/packets/wpk-home` (the never-used Phase 3 pilot home) can be deleted once
  this works.

## 6. Switch :7878 to SLURM (a9550)

Copy the `[sched]` part of the pilot config (`/packets/wpk-home/config.toml`)
into `~/.work-packet/config.toml`, which is now `/packets/wpk-home-main/config.toml`.
`node_env` keeps `WPK_HOME` at the symlinked path:

```toml
[sched]
backend = "slurm"
default_size = "c2"
spare_size = "c2"
node_env = "export WPK_HOME=$HOME/.work-packet PATH=/packets/opt/wpk-venv/bin:$HOME/.local/bin:/usr/local/bin:$PATH"

[sched.slurm]
partition = "wpk"

[sched.ide]
transport = "mtls"

[sched.sizes.c2]
cpus = 2
mem = "6G"
label = "2 CPUs"
description = "any host; light steps"

[sched.sizes.c4]
cpus = 4
mem = "12G"
label = "4 CPUs"
description = "any host; may land on the slower p5810"

[sched.sizes.c8]
cpus = 8
mem = "24G"
label = "8 CPUs"
description = "any host; may land on the slower p5810"

[sched.sizes.c4-fast]
cpus = 4
mem = "12G"
constraint = "fast"
label = "4 CPUs, fast host"
description = "a9550 only; for simulation that must not run slowly"

[sched.sizes.c8-fast]
cpus = 8
mem = "24G"
constraint = "fast"
label = "8 CPUs, fast host"
description = "a9550 only; for simulation that must not run slowly"

# Pilot only: forces a job onto p5810. Remove after step 7.
[sched.sizes.c2-p5810]
cpus = 2
mem = "6G"
extra = ["-w", "p5810"]
label = "2 CPUs, p5810"
description = "pinned to p5810 for bring-up"
```

Keep the existing `max_concurrent`, `[server]`, `[ide]`, `[desktop]` and
`[[forge]]` sections. Also decide on memory per CPU: at 3 GB per CPU and
`RealMemory=45056`, a9550 fills at about 14 CPUs' worth (7 `c2` jobs), and
after that work spills to p5810. That limit sets when p5810 gets used.

Start the board again (it was stopped in step 5) the way you normally launch `wpk serve`. Then check that a
step goes through SLURM:

```sh
squeue -u $USER                     # steps now show up as jobs
```

Packets that use the DFM event socket should stay on a9550 (`-fast` sizes)
until that gap is fixed (`docs/dfm-events.md`).

## 7. Pilot: one step pinned to p5810

1. Choose a low-stakes packet. Allow the pinned size in its project:
   `wpk set sizes=c2,c2-p5810,c4,c4-fast` (or edit `project.toml`).
2. Start a step and ask for `size: c2-p5810` in `.pending/memento.md` (§2,
   "How a step gets the fast host", in the plan).
3. Check:
   - `squeue -o '%i %j %N %T'` shows the job on `p5810`
   - the board shows live output, status and the finish
   - `ssh p5810 'pgrep -af "wpk step|claude -p"'` shows it running there
   - the step's Python/tests ran (no `python3.12: not found`)
4. Things likely to break, and where to look:
   - `claude` not found or not logged in: `ssh p5810 '~/.local/bin/claude -p hi'`
   - `WPK_HOME` not readable: `ssh p5810 'ls ~/.work-packet/config.toml'`
   - job failure output: `sacct -j <id> -o JobID,State,ExitCode,NodeList` and the
     step's run directory

## 8. Let work spill over

Once the pilot passes:
- remove `c2-p5810` from the config and from project size lists
- leave `-fast` on simulation-heavy projects, and plain sizes on everything else
- watch `sinfo -N -o '%N %C %e'` under normal load. p5810 should show
  allocated CPUs once a9550's memory fills up

Then mark §5 Phase 3 done in `docs/multi-machine-plan.md`.
