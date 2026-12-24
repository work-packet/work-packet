# Renaming `.work-packet` to `.wpk`

**Goal:** one canonical name. The home is `~/.wpk`, and each project's folder
is `<folder>/.wpk`. Existing homes and projects move over by themselves, with
nothing to run by hand. Once a move is done, nothing points at the old name.

This comes before G1 in `docs/go-redirect-plan.md`, so wpkd writes
`~/.wpk/go.html` from the start.

## Status

- [x] R1. Name: `layout.DOT = ".wpk"`, and every hard-coded `.work-packet` uses
  it. New homes and projects get `.wpk`.
- [x] R2. Home: moved the first time any `wpk` command looks for it.
- [x] R3. Projects: moved by wpkd one at a time, each only when idle.
- [x] R4. Claude session folders: moved with the run folders, here and on
  other hosts.
- [x] R5. `wpk check` reports anything still using the old name.
- [ ] R6. Tests and docs.

### Status notes

- 2026-12-05: plan written, then R1–R6 built (uncommitted). Nothing has moved on
  the live home: the installed venv (`/packets/opt/wpk-venv`) still runs the old
  code.
  - **Test isolation.** Tests that never set `WPK_HOME` used the real
    `~/.work-packet`. With R2, such a test renamed the real home.
    - It happened three times, all from one test run that was still going, and
      each time I put the name back by hand.
    - wpkd was already stopped (it stopped cleanly at 21:52:42, before the
      runs), and no file in `/packets/wpk-home-main` changed.
    - `tests/conftest.py` now gives every test its own `WPK_HOME`
      (`_own_home`).
  - **To roll out:**
    1. Reinstall the venv.
    2. Start wpkd. Its first `registry.home()` renames `~/.wpk` on a9550.
    3. Its rename thread then moves idle projects, 8 a minute, and rewrites
       `node_env` in `config.toml`.
    4. p5810 renames its own `~/.work-packet` the first time a job runs there.

## What exists today (a9550, 2026-12-05)

**The home.** `~/.work-packet` is a symlink to `/packets/wpk-home-main`, on both
a9550 and p5810. Renaming a symlink is one atomic step, and nothing inside the
home moves.

**`[sched] node_env` in `config.toml`.** It holds
`export WPK_HOME=$HOME/.work-packet`, so every SLURM job names the old home
explicitly.

**Projects.**
- 63 of the 81 registry entries are `<folder>/.work-packet` folders on
  `/packets`.
- 64 of the home's `runs/<id>` links point into them, as absolute paths.
- Cards of spawned packets sit in `.work-packet/runs/<root>/sub/` and are in
  `index.db` by path.

**Claude sessions.**
- Steps run with the run folder (`<folder>/.work-packet/runs/<id>`) as their
  working directory.
- Claude Code keeps each session's history in
  `~/.claude/projects/<cwd with every non-alphanumeric character as ->/`. 21 of
  those folders on a9550 are for runs.
- A run folder that moves loses its sessions unless those folders move with
  it. Without them, the next step's `--resume` fails.
- p5810 has its own `~/.claude`.

**Old paths in records.** About 2,400 blobs plus console, log, brief and IDE
logs name `.work-packet` paths. These are records of what happened, and they
stay as they are.

## Design

### R1. One name

- `layout.DOT` becomes `.wpk`.
- `layout.OLD_DOT = ".work-packet"` exists only for the move.
- `is_packet_layout` recognises both names, so a project that hasn't moved yet
  keeps working. It still reads as the packet layout, not the legacy one.
- Anything that creates a home or a project uses `DOT`.
- The lists of folders to skip use both names: studio, presence, closeout and
  docs.
- The `~/.work-packet` defaults in `check.py` and `hookcmd.py` go through
  `registry.home()`.

### R2. The home: moved on first use

`registry.home()`:

- **No `WPK_HOME`:** the home is `~/.wpk`. If `~/.wpk` doesn't exist and
  `~/.work-packet` does (a folder or a symlink), it is renamed to `~/.wpk` with
  one `rename(2)`.
  - If two processes race, the second one's rename finds nothing and
    `~/.wpk` is there.
  - Each host renames its own `~` entry the first time `wpk` runs there.
- **`WPK_HOME` set:** it is used as given.
  - There is one exception for an old setting. If it ends in `/.work-packet`,
    that path is gone, and a `.wpk` next to it exists, the `.wpk` is used.
  - The reverse also holds. If it ends in `/.wpk`, that is missing, and a
    `.work-packet` exists, the `.work-packet` is renamed. That way the new
    `node_env` works on a host that hasn't moved yet.
- **Checked once per process:** once a home is known to exist, it is
  remembered, so the common path costs nothing.

No compat symlink is left behind:

- Steps get the home from `registry.home()`, not from a stored path.
- A step running across the move calls `wpk`, which finds `~/.wpk`.

### R3. Projects: moved by wpkd, when idle

When wpkd starts, and then with each runner pass while any are left, it moves
every registry entry whose path ends in `/.work-packet` and is idle. It moves
at most 8 projects per pass, so a start never stalls.

**Idle** means all of these:

- No packet in `runs/` holds a live `.lease`. This covers steps on every host,
  since the leases are in the shared folder.
- No process of this user on this host has its working directory under the
  folder. That covers consoles, IDE servers, terminals and running jobs.
  - Processes on other hosts that aren't steps aren't covered. A `.wpk` move
    while someone `cd`s into the old name on p5810 is the accepted risk.

The move, under the project's registry lock:

1. **The folder.**
   - Rename `<folder>/.work-packet` to `<folder>/.wpk`.
   - If the destination already exists, skip the project and say so.
   - If an earlier move was cut short (the old folder is gone and the new one
     exists), only fix the entry.
2. **The registry entry.** Set `path` to the new folder.
3. **Git.**
   - In a git clone, add `/.wpk` to `info/exclude` before the rename, so git
     never sees the folder as untracked.
   - Then drop the `/.work-packet` line.
4. **The home's `runs/<id>` links.** Re-point the ones that point into the old
   folder.
5. **`index.db`.** Change the path prefix of cards under the folder, instead
   of dropping and re-reading them.
6. **Claude session folders on this host.** Rename
   `~/.claude/projects/<old run dir>` to `<new run dir>` for each run.

The links inside a run (`work/<name>`) are relative, at the same depth, so they
still work after the move.

On its first pass, the state host also rewrites `config.toml` once:
`$HOME/.work-packet` becomes `$HOME/.wpk`, and `~/.work-packet` becomes
`~/.wpk`.
- This is safe before p5810 has moved. A `WPK_HOME=$HOME/.wpk` there
  renames p5810's own `~/.work-packet` (R2).

### R4. Claude sessions on other hosts

When a step starts with `--resume`, the Claude harness checks whether
`~/.claude/projects/<cwd>` is missing while the same path with `.work-packet`
for `.wpk` exists. If so, it renames that folder first. This covers p5810's
`~/.claude` and anything the wpkd move missed.

### R5. `wpk check`

`wpk check` warns about three things:

- an entry still at `.work-packet` (and why it hasn't moved: busy, or the
  destination exists)
- a `~/.work-packet` left next to `~/.wpk`
- `config.toml` text still naming `.work-packet`

### Not changed

- Records of what happened: blobs, logs, console transcripts, briefs and IDE
  server logs.
- Archived projects' `.restored.json`.
- The legacy v0.2 layout (`project.toml` beside `packets/`).

## Results

Filled in after the build.
