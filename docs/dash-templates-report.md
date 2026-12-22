# Task templates in the dash: report (2026-12-05, a9550)

For `/packets/wpk-dash-task-templates.md` §6. Committed and pushed on 2026-12-06 (last section).

## Step A: `50911ce`

- The checkout had 126 uncommitted changes (`cli.py` and `tests/conftest.py`
  among them), so `git merge` would have refused. Instead `git diff e1373ea
  50911ce` was **applied to the working tree** (clean, no conflicts). No commit.
  Once the local work is committed, `git merge origin/main` sees the same
  change on both sides and should resolve cleanly.
- Suite: 1756 passed, 15 skipped, **1 failed**: `test_ledger.py::
  test_a_reply_is_counted_once_across_revisions_resumes_and_passes` (still
  there; a9550's ledger changes do not fix it). The 3 `test_dash_load.py` and
  `test_studio_record.py` failures from p5810 **pass** here (`[home]` support),
  so no isolation fixture was added. The gap they showed (tests read the host's
  config) was not looked into further.

## Step B: templates on New packet

Files:
- `src/work_packet/starters/template.py` (new): `TemplateStarter`, `starter_of`.
- `src/work_packet/starters/__init__.py`: `Field` takes `choices`, `default`.
- `src/work_packet/dash/app.py`: `templates_of`, `_starter_of` (resolves
  `template=` / `starter=template:<name>` for all four handlers), `bg_of`;
  preview adds the template's notes (setup commands).
- `src/work_packet/dash/templates/new.html`: Templates row (badge, `[asks: …]`
  tooltip, broken files listed); checkbox (`bool`, with a hidden `no`), select
  (`choice`), numeric text (`int`); required marked `*`.
- `src/work_packet/dash/new.js`: changing Board reloads with what was typed.
- Tests: `tests/test_dash_templates.py` (9).
- Docs: `docs/dash-tasks.md` §3.1 and status log; `docs/prompt-intake.md` T3
  marked partly done (what's left is listed); `docs/writing-a-starter.md`
  ("Without code: a task template").

Suite after: 1765 passed, 15 skipped, 1 failed (the same ledger test).

The live page (`/new`) on a9550 now shows:

    Templates  Onboard a Verilog IP into Featherweight-IP [package agent-skills-fw-ip]

## Step C: the install

- **Real install:** `~/projects/work-packet/work-packet/packages/python`, an
  **editable** install of this checkout (`direct_url.json` editable). The dash
  (`wpk serve`, pid 752555) runs from it. So A/B already updated its code.
- `agent-skills-fw-ip==0.1.0` installed into it (uv).
- Skills regenerated: all 22 `wpk` paths in `~/.claude/skills/wpk-*` and
  `~/.codex/skills/wpk-*` name `packages/python/bin/wpk`; none name
  `/packets/opt/wpk-venv`. The home directory is local disk on a9550, so
  p5810's copies are separate and still need regenerating there.
- `wpk template list`: `fw-ip-onboard … (package agent-skills-fw-ip)`;
  `wpk template check`: no errors; `wpk doctor`: `✓ plugin agent-skills-fw-ip`.
- Restarted: wpkd via `wpk serve --restart` (in place, same pid; it waits for
  running steps). No separate runner process was found.
- Live Preview of fw-ip-onboard (nothing created): the four inputs
  (`intake.md`, `seed-ivpm.yaml`, `seed-envrc`, `seed-gitignore`), branch
  `wpk/onboard-wb_dma`, "held for setup".
- **`/packets/opt/wpk-venv`: owner's decision needed.** `[sched] node_env` in
  both `/packets/wpk-home*/config.toml` and `~/.wpk/config.toml` still puts it
  on cluster jobs' `PATH`. Left as is (hot-patched, backup in place).

## Where the design differed from the code

- `[origin] kind` stays the starter's (`repo`, `folder`) with
  `origin.template = <name>`; `templates.recipe` only `setdefault`s
  `kind = "template"`. The CLI does the same, so the dash was left matching it.
- The page has no "how to start" radio button to default to *held*. It has
  buttons, and every one except "Hand to runner" holds the packet, so a
  template's `hold: true` needs nothing more. The preview already says "held
  for setup".
- `setup.run` is still not run (T5) in a9550's code either; the preview says so.
- Known issue as designed: `ip=wb_dma` → packet `fw-wb_dma` (fix belongs in
  agent-skills-fw-ip 0.1.1).
- Two stale `tests/fake_ide.py` processes (about 3 h old, from earlier runs)
  are still running; they were left alone.

## Committed and pushed (2026-12-06)

Pushed `50911ce..3114ef7` to the forge's `main`:

- `2fd130b`, `4f3012c`: the two shared-state commits, with `a9550` in
  `tests/test_shared_state.py` replaced by `hosta` (fixed inside the unpushed
  commit, since CI's identifier check rejects it and the repo is public).
- `d14ee84`: merge of `origin/main` (`50911ce`).
- `58f420f`: all other tracked local work, plus the untracked modules it
  imports (`dash/channel.py`, `dfmrelay.py`, `rename.py`, `stepcache.py`) and
  their tests. `docs/dfm-events.md` no longer names the host.
- `3114ef7`: task templates on New packet.

Untracked plans, reviews and logs (`docs/*-plan.md`, `docs/prompt-intake.md`,
this report, ...) were not committed. The pre-push state is kept as
`backup/pre-push-20261206` (old HEAD `dfa1f06`). The stash was applied and
dropped.

Clean-checkout suite on `3114ef7`: 1760 passed, 20 skipped, 1 failed (the
known ledger test).
