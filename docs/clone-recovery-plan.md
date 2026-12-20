# Recovering from a failed `ivpm clone`

Status: **partly implemented** (2026-12-20), in a simpler form than below:

- `starters.make(..., keep_failed=True)`: when the repo cloned but the `deps`
  step (ivpm) failed and `ivpm.yaml` is there, the clone is kept and the
  packet is made **held**, with `origin.setup_failed = "deps"` and
  `origin.setup_error` in `project.toml`, and the error (last 60 lines) as the
  input `setup-failure.md`. A clone that fails itself, and Cancel, still
  remove everything. `starters.setup_failure(plan_or_folder)` reads it back.
- Dash Create always keeps (you are watching): the page says the dependencies
  failed and gives **Open it to fix** instead of jumping to the packet.
  Discard is removing the packet from its page; no blocking ask.
- CLI: `wpk start --keep-on-fail`; default stays discard.
- Not done: the `wpk repair` Claude session (§2) and a packet-page "fix up"
  button. For now you open the packet (desk, console or shell) and fix it.

## Today

`starters.make` (`src/work_packet/starters/__init__.py`) runs `_clone`, which
for the ivpm tool runs `setup.ivpm_clone` (`setup.py:871`). On a non-zero exit
it raises `SetupError`; `make` catches it, `_undo` removes the folder, and the
caller gets `StartError`. Nothing is left. The only record is the create
journal (`$WPK_HOME/runs/create/<id>.jsonl`). So a failure late in the
dependency fetch (one bad package, an auth prompt, a branch missing in one
sub-repo) throws away a mostly-good clone, and you redo it by hand outside wpk.

## What changes

A failed clone becomes a choice, not an automatic removal:

- **Discard** — today's behaviour: remove the clone, make nothing.
- **Fix it up** — keep the clone, make the packet *held* (no runner), and open
  an interactive session in it with the failure in hand. You (with the agent)
  finish the clone/deps, then release the packet as usual.

### 1. `make` keeps a failed clone when asked (`starters/__init__.py`)

- New `make(..., on_clone_fail=None)`. `None` keeps today's behaviour (watch
  triggers, `--recipes` batches, tests stay unchanged).
- `"keep"`: when the failure is in the `clone`/`deps` step *and the folder
  exists and is non-empty*, don't `_undo`; carry on to the `files` step with
  `hold=True` and `origin.setup = {"failed": "clone"|"deps", "error": <tail>,
  "log": <journal path or a copy>}`. Write the ivpm output tail into the
  packet as an input (`clone-failure.md`) so the session and the runner see it.
- `"ask"`: a callback `decide(error) -> "keep"|"discard"`, called from the job
  thread at the failure point. This is what the dash and the CLI use.
- If ivpm failed before anything was cloned (empty/missing folder), there is
  nothing to keep: always discard, as now.

### 2. The repair session (new `repair.py`, modelled on `resolve.py`)

- `repair.brief(pkt, proj)`: the opening message — the command that ran
  (`ivpm clone -b … url folder`), the last ~40 lines of output, the folder,
  and the job: get `ivpm update` (or the clone) to complete, then say what was
  wrong. A short system prompt in `prompts/repair.md`: fix the workspace, don't
  start the packet's objective, finish with `wpk checkpoint` noting the fix.
- `repair.argv/env` reuse `resolve.harness` and `resolve.env`.
- CLI: `wpk repair <packet>` (exec's the harness in the packet folder, like
  `wpk resolve`; `--print` prints the brief).
- Dash: the same server-pty session `resolve.js` uses, launched from the
  packet page by a "Fix up the clone" button shown while `origin.setup.failed`
  is set. The button clears once the packet is released or the flag is
  cleared (`wpk repair --done`, or the session's checkpoint).

### 3. Where the choice is offered

- **Dash Create page** (`dash/newjobs.py`, `new.js`): on a clone/deps failure
  the job emits `{"k": "ask", "kept": folder}` and waits (with a timeout →
  discard). `new.js` shows the error plus two buttons, *Discard* and *Fix it
  up*; *Fix it up* posts to `/new/<job>/keep`, the job finishes the packet and
  the page goes to the packet with the repair session open.
- **CLI `wpk new`**: on a TTY, prompt `ivpm clone failed. [d]iscard / [f]ix it
  up in a session?`; `f` makes the held packet and exec's `wpk repair`.
  Non-TTY: new flag `--keep-on-fail` (keeps and prints the `wpk repair`
  command); default stays discard.

### 4. Not changed

- The git clone path (`setup.clone_packet`) gets the same treatment only for
  its `deps` step (ivpm update); a failed `git clone` leaves nothing useful.
- Cancel still discards.

## Steps

1. `make(on_clone_fail=…)` + held packet + `clone-failure.md`; tests in
   `tests/test_starters.py` with a fake failing ivpm.
2. `repair.py`, `prompts/repair.md`, `wpk repair`.
3. CLI prompt / `--keep-on-fail`.
4. Dash: job `ask` event, keep endpoint, `new.js` buttons, packet-page button.
5. Docs: `docs/starters-v1.md`, `docs/dash-create-progress-design.md`.

## Open question

- Should the repair session be an interactive Claude session (as above), or
  just a plain shell in the clone (`dash/shells.py`)? Proposal: Claude, with
  the plain shell still a click away on the packet page.
