# Routing job sizes to hosts: options

Written 2026-12-20. Goal: send light jobs, especially IDE jobs at the `look`
size, to p5810 first. That leaves a9550, which is about 2.7× faster, free for
compute steps. A light job may still fall back to a9550 when p5810 is full
or down.

## What happens today

- **There is no separate "profile" concept: a profile is a *size*.**
  `[sched.sizes.<name>]` is the only job shape, and step jobs and IDE jobs
  share it (`sched/config.py` `Size`).
- **A size can already carry SLURM routing:**
  - `partition` becomes `-p`.
  - `constraint` becomes `--constraint`.
  - `extra` is passed to `sbatch` as given (`sched/backends/slurm.py:110-126`).
  - LSF has `queue`, `resources` (merged into `-R`) and `extra`.
- **Host order comes only from slurm.conf.** a9550 has `Weight=1` and
  `Features=fast`. p5810 has `Weight=10` and no features. Every
  unconstrained job therefore fills a9550 first, and that includes `look`.
- **The pilot config (`/packets/wpk-home/config.toml`) does not define
  `look`.** It still gets the built-in one (1 CPU, 6G, no routing), because
  sizes merge key by key.
- **An IDE job opened without a size gets `[sched] default_size`.** On the
  pilot that is `c2`, not `look` (`dash/ide.py:819`, `dispatcher.py:471`). No
  setting gives IDE jobs a default size of their own.
- **IDE jobs on a batch backend skip the pool limits.** They are submitted
  straight away (`dispatcher._ides`). Where they land is up to SLURM alone.

Checked with `sbatch --test-only` on the pilot partition:

| Request | Placed on |
|---|---|
| `-c1` | a9550 |
| `-c1 --prefer=fast` | a9550 |
| `-c1 -w p5810` | p5810 |
| `-c1 --prefer=slow` | **rejected**: "Invalid preferred feature specification". p5810 has no feature to prefer yet. |

slurmctld accepts `--prefer`; `-c1` allocates 2 processors because
`CR_Core_Memory` hands out a whole core.

## Options

### A. Soft preference with `--prefer`, configuration only (recommended now)

1. slurm.conf on a9550 **(sudo)**: add `Features=slow` to p5810's
   `NodeName` line, then run `scontrol reconfigure`. A name like `light`
   works too.
2. Pilot `config.toml`:
   ```toml
   [sched.sizes.look]
   cpus = 1
   mem = "6G"
   extra = ["--prefer=slow"]
   label = "1 CPU, light"
   description = "p5810 first; a9550 only if p5810 is full"
   ```
3. Optional: add `[sched.ide] default_size = "look"` so a blank IDE request
   doesn't take `c2` on a9550. That needs option D.

- **For:** no code change. The job falls back to a9550 instead of waiting, and
  compute sizes are unaffected.
- **Against:**
  - The routing is hidden in `extra`, so the size tooltip doesn't show it.
  - It is SLURM-only.
  - It applies to `look` *steps* as well as IDE jobs. That is probably what
    you want, since `look` steps are light too.
- **Check after setup:**
  - `sbatch --test-only -p wpk -c1 --prefer=slow --wrap true` should land on
    p5810.
  - With p5810 drained, the same command should land on a9550.
  - The fallback rule ("if a node set isn't available with those features,
    the plain constraint is tried") is from the Slurm docs. Confirm whether
    it applies when p5810 is *busy* and not only when it is down.

### B. Hard pin, configuration only

Use `constraint = "slow"` in place of `extra = ["--prefer=slow"]`, or
`extra = ["-w", "p5810"]`.

- **For:** placement is predictable.
- **Against:** IDE jobs pend whenever p5810 is down or full, for example
  after an NFS or automount outage (see `docs/p5810-bringup.md` §1). That
  is worse than a slow host. Use it only for jobs that *must not* use a9550.

### C. A separate SLURM partition

Add a `light` partition that holds only p5810 (or both nodes, with
`PriorityTier`), and give the size `partition = "light"`. Submitting to two
partitions (`-p light,wpk`) gives fallback.

- **Against:** SLURM starts a multi-partition job wherever it can start
  earliest. When both partitions are idle, the choice is harder to predict
  than with `--prefer`. It also adds a partition to run. It's only worth it
  if you later want per-class limits such as `MaxTRES` on light work.

### D. Code: routing as first-class size keys (recommended next)

These are small changes.

1. **A `prefer` size key.** On SLURM it becomes `--prefer`. On LSF it becomes
   host preference (`-m "p5810+2 a9550+1"`) or an `order[]` section in `-R`.
   It is validated in `schema.py` (`SIZE_KEYS`) and shown in `Size.describe()`
   / `title`, so the IDE picker says "p5810 first". Touches
   `sched/config.py`, `schema.py`, `backends/slurm.py` and `backends/lsf.py`,
   plus tests against `tests/fakebatch/`. The local backend ignores it, since
   it has only one host.
2. **`[sched.ide] default_size`.** It is used when an IDE request names no
   size, before `[sched] default_size`. Touches `dash/ide.py:_size_name`,
   `dispatcher._ides` and the `"ide"` keys in `schema.py`. This handles "IDE
   jobs default to `look`" without changing what steps get.
3. **Optional per-kind override**, only if `look` should route differently
   for IDE jobs and for steps. Either:
   - remap with `[sched.ide] sizes = { look = "look-ide" }`, or
   - define separate sizes (`look`, `ide`) and limit the IDE picker to a
     list, `[sched.ide] sizes = ["ide", "c4"]`.

   The second is simpler and makes the choice visible. Don't add size
   tables nested per kind.

### E. Not viable: changing node `Weight`

Weight applies to every job on the node. Lowering p5810's weight would send
compute work to the slow host too.

## Recommendation

1. Do **A** now. You run the slurm.conf edit (sudo); the config edit and the
   `--test-only` checks need no code.
2. Then build **D.1 and D.2**:
   - **D.1** makes the preference visible and validated.
   - **D.2** makes a plain "open IDE" use `look`, so it lands on p5810.
3. Hold off on **D.3** until there is a light step that should *not* prefer
   p5810.

Not covered by this routing, but needed before IDE jobs on p5810 work well:

- The IDE transport is already `mtls`. That is required for IDE jobs on
  another node.
- p5810 needs its own Claude login.
- `/packets` must be mounted there (bring-up steps 1–2).
