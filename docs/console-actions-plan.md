# Console actions: dash tasks from the console, and a read-write switch

Status: **built** (2026-12-11), not yet tried in a running dash. See *Status* at the end.

## Why

Asked "create a new packet on the psstools board named pss-in-ai-age, copy the
deck build script and notes from pssc-debug, open VS Code for me", the console
agent answered with a manual recipe: `mkdir .wpk`, a hand-written
`project.toml` (wrong), `code <dir>`. The agent is read-only by design
(`dash/agent.py` `TOOLS`/`ALLOWED`), there is no slash command that makes a
packet (`/packet` only drafts into the New packet form), and the primer
(`prompts/console.md`) does not mention `wpk start`.

Everything it needed exists: `wpk start folder name=… board=… inputs=…
--open ide-web` makes the folder, registers it on the board, puts the inputs
in, and opens web VS Code (`look` size by default, `[sched] default_size`).

## Principles

1. **The agent keeps its full view.** The server runs as the logged-in user.
   The agent's Read/Grep/Glob anywhere the server can see, `ls`, and the
   read-only `wpk` commands are kept in both modes. It needs them to work out
   what went wrong (a failed clone, a stuck job) and ask how to recover.
2. **Dash tasks become slash commands, added on top.** What you do by a click
   or a form entry on the dash gets a console command that runs the same code
   as the dash route: the same checks (`_writable`, `ctx.allowed`), the same
   runner poke, a card in the transcript.
3. **The switch decides who runs them.** Read-only: the agent proposes, you
   click Run (today). Read-write: its proposals run at once, except the ones
   marked dangerous.
4. **Asking is part of the flow.** For example: read the state, say what is
   wrong, ask which recovery you want, act on your answer.
5. **File changes go to a session that can edit.** Fixing a partial clone in
   place (re-running `ivpm update`, git) goes to a repair or studio session
   (docs/clone-recovery-plan.md §2). The console agent gets no Write/Edit and
   no general Bash.

## Design

### 1. Shared action functions (`dash/acts.py`, new) — *not needed for /start and /ide*

As built, `/start` runs `starters` and the dash's own `CreateJobs`
(`dash/newjobs.py`, passed in as `Ctx.jobs`), and `/ide` sends you to the
packet page with `?open=ide-web[&size=]`. That page's existing auto-open form
takes the packet and opens VS Code. The lifting below is still worth doing for
commands whose logic only lives in a route (`board_move`, the sched routes).

The dash's logic lives in the route handlers in `dash/app.py`:
`new_create` (2589), `ide_open` (2421), `board_move` (761), `close_post`,
and the sched routes. Move the core of each into a plain function that takes
`(home, who, args)` and returns an `executor.Outcome`-like result
(`ok, text, href, job`). Both the route and the slash command call it. The
routes keep their form parsing and redirects.

- `start(recipe, start=STARTS…)`: `starters.preview` (refusals at once),
  then `jobs.start` as `new_create` does in the background (`bg`) case. It
  returns the job id, its log URL, and the packet page once made.
- `ide(entry, wpid, how="web", size=None)`: `actions.claim`, `ide.resolve`,
  `ide_backend.register`, and the `/ide/<key>/` URL.
- `board_move(entry, board)`, `close(entry, wpid, delete=False)`, `todo(text,
  board)`, and the sched actions (`size`, `hold`, `prio`, `cancel`).

### 2. New slash commands (`dash/console.py`)

| command | dash equivalent | `changes` | `danger` |
|---|---|---|---|
| `/start <starter> key=value… [--open ide-web\|ide-desktop] [--go]` | New packet | yes | no |
| `/ide [packet] [size]` (size defaults to `look`) | Open in VS Code | yes (takes it) | no |
| `/take [packet]` | Take | yes | no |
| `/board <board> [@project]` | Move to board | yes | no |
| `/todo <text>` | Inbox | yes | no |
| `/size`, `/hold`, `/prio`, `/cancel` | Sched page | yes | no |
| `/close [@packet] [--delete]` | Close | yes | **yes** |
| `/drop` (exists) | Drop | yes | **yes** |
| clone keep/discard (when clone-recovery lands) | its prompt | yes | no |

`Cmd` gains `danger`. `/start` takes the same `key=value` fields as `wpk start`
(one parser: `starters.from_values`). The starters also get a **`copy=F,G`**
field. It copies files into the packet's workspace (`work/` or the folder),
where `inputs=` puts them in `.wpk/state/` as references. That covers
collateral like the deck build script.

A `/start` card links to the job log and follows the job (`busy` until it ends).
When the job fails, the card shows the error and the log path, so the agent
can read the log and, for a clone failure, offer the recovery choice.

### 3. The read-write switch

- `meta.json` gets `access: "ro" | "rw"`. It defaults to `ro`, and `/new` always
  starts read-only.
- To change it: a switch in the drawer header (`templates/base.html:299`, next
  to `.con-model`), and `/rw` and `/ro`. Both are in `NOT_PROPOSED`: only the
  person flips it. Each switch is in the transcript as the command's card, with who ran it.
- Who may: a new `authz` action `agent-write` (`sched/authz.py` `ACTIONS`).
  Today that is the home owner and trusted tailnet users, as for every action.
- The effect: in `line()`'s `auto` callback, a proposal runs at once when its
  command is in `AUTO` (`show`, `questions`, `help`), **or** the conversation
  is `rw` and the command is not `danger`. Dangerous ones keep their Run button.
- A cap: at most N (`[console] max_actions`, default 5) changing commands run
  automatically per reply. Past the cap they wait for a click, with a note saying why.
- The primer says the current access every reply (it is rebuilt each time), and
  what that means: "your proposals of these commands run at once".

### 4. Opening tabs

`go` results open the page today only for a command you typed
(`console.js:204`: `location.href = r.href`). Changes:

- A `go` from an agent proposal (`cmd` event with `ref`) opens in a new tab
  (`window.open(href, "_blank")`), not over the page you're on.
- Browsers block `window.open` without a click. An automatic run is not a
  click. So the card always shows a prominent **Open** button as well, and the
  first block shows a one-line hint to allow pop-ups for the board. Typed and
  clicked commands are user gestures and open directly.
- `/ide` returns the packet page with `?open=ide-web` as `href` with `go: true`.

### 5. The model

It is selectable already: `/model <name>` per conversation, `[console] model`
for the default (`schema.py:124`, `haiku`). Changes:

- Default `model` becomes `sonnet`. The console does little per reply, so a
  stronger model is cheap and is right more often (the reply that opened this
  plan made up a layout).
- `.con-model` in the header becomes a picker (haiku / sonnet / opus, plus
  whatever is configured), so you can change it without knowing `/model`.
- `budget_usd` per reply goes from 0.5 to 1.0, so a sonnet or opus reply that
  reads a few logs is not cut off. Keep the "over budget" message
  (commit 31a7055).

### 6. The primer (`prompts/console.md`)

- "What you can do" describes both modes. In read-only mode: propose. In
  read-write mode: the listed commands run when you propose them, and the
  dangerous ones still need a click.
- A "making packets" section: use `/start`, with the starter fields (it may
  run `wpk start --list` and `wpk start … --dry-run --json` to check a recipe
  first). Never hand-write `.wpk/`.
- A "recovering" section: read the log, say what failed, ask, then act.
- Add `wpk start --list`, `wpk start --dry-run`, `wpk context`,
  `wpk template list|show` to `WPK_RO` (`dash/agent.py`). They are read-only.

### 7. Asking, waiting turns, and the person's instructions (2026-12-11, after use)

A transcript (`~/.wpk/console/20261211T183724-7e1d48`) showed four faults:
the agent wrote "Once you confirm, I'll run:" over a fenced `/start`, which was
proposed and ran at once in read-write; the follow-up "Oh, and open the session
in a 'look' vscode session" was refused as busy and lost;
`dir=/packets/verilator/verilator-rand-coverage` made
`…/verilator-rand-coverage/verilator-rand-coverage` (`dir` is the parent); and
with no board `dir` and no `[packets] root` the folder fell back to the server's cwd.

- **`/ask <question> | <choice> | …`** (`console.c_ask`, `raw`: not shell-split, so
  apostrophes are fine). It runs at once and shows a card with a button per choice;
  a click sends the choice as the person's next message.
- **Auto-runs happen when the reply ends** (`Agents._run_props`), as the primer
  always said. When the reply has an `/ask` (a proposal marked `hold`), or was
  cancelled, the proposals that change state don't run: a `held` event gives them
  back their Run button.
- **A message sent mid-reply goes next** (`Agents.ask(queue=True)`): it is in the
  transcript at once ("goes next"), and when the reply ends everything that waited
  is sent as one turn. The primer and the access are taken as that turn starts.
  `/cancel` drops what waited, with a note.
- **`/start` refuses** `dir=<…>/<name>` (says to use `folder=`), and refuses when
  there is no folder to put it in rather than using the server's cwd.
- **`wpk context`** lists every board's folder.
- **The person's instructions** go in the primer every reply: `$WPK_HOME/console.md`
  (console only), `$WPK_HOME/agent.md` and `boards/<board>.md` (every agent that makes
  packets, already shown by `wpk context`), with their paths, so the agent can say
  where a new preference goes. The guide says they win over it.
- Config: `[packets] root = "/packets"` set in `~/.wpk/config.toml` (backup
  `config.toml.bak-20261211`), so packets go in `/packets/<board>/<name>` everywhere.

## Steps

1. `acts.py`: lift `start` and `ide` out of `app.py`. The routes call them,
   and the existing dash tests still pass.
2. `copy=` starter field and its tests.
3. `/start` and `/ide`, with job following on the card.
4. `access` in meta, `/rw` and `/ro`, the header switch, authz `agent-write`,
   `danger`, the per-reply cap, and auto-run in `line()`.
5. New-tab opening, and the Open button.
6. The rest of the commands: `/take`, `/board`, `/todo`, the sched commands, `/close`.
7. The model: sonnet default, header picker, budget.
8. Primer and `WPK_RO` additions.
9. A real-model check (sonnet): the pss-in-ai-age request in read-write mode
   makes the packet, copies the files, and offers or opens the IDE. In
   read-only mode it proposes `/start …` and `/ide …`.

## Open questions

- Should read-write last for the conversation (as above) or only for one reply?
- Should `/close` without `--delete` really be dangerous? It is reversible
  (`wpk closed` reopens).

## Status

- 2026-12-11: plan written.
- 2026-12-11: built, with tests (`tests/test_console.py`, `tests/test_starters.py`):
  - `copy=` starter field (`starters/__init__.py`: `_copies`, `make`, `from_values`).
  - `/start` (job follows: `CreateJobs.start(on_done=)` appends a `cmd` event with `job`).
  - `/ide [packet] [--desktop] [--size=NAME]`, with `size` passed through the auto-open form.
  - `/rw`, `/ro`, `meta.access`, authz `agent-write`, `Cmd.danger` (`/stop`, `/done`,
    `/drop`, `/answer`), `[console] max_actions` (5), auto-run in `proposed(text, rw, cap)`.
  - Drawer: access switch, model picker (`<select class="con-model">`), and a new tab
    for `go` cards from agent runs or finished jobs, with a note when it's blocked.
  - Model default `sonnet`, `budget_usd` 1.0. The primer says the access each reply and
    has a "Making a packet" section. `WPK_RO` adds `context`, `template list|show`,
    `start --list`, `start --dry-run`.
- 2026-12-11: step 6 and templates:
  - `/take`, `/board <board> [@project]`, `/todo [@project] [--board=] <text>`,
    `/prio`, `/size`, `/hold [release|reason]`, `/next [off]` (all `[@target]`),
    `/close [@project] [--drop] [note]` (danger; `--delete` opens the Close page, which
    shows what would be lost). There's no `/cancel` for sched jobs: `/cancel` is the
    agent reply's.
  - `/close` and `/rw` need the board's owner (`Ctx.owner` = `app.is_owner`).
  - `/start <template> …` works as in New packet (`template.starter_of`).
  - The guide says a request may take several steps; one `/start` is one way, not the only one.
- 2026-12-11: step 9, a real-model check (`tests/test_console_live.py`, `WPK_LIVE=1`,
  sonnet, $0.10). The request made `pss-in-ai-age` on psstools with the deck script and
  notes copied in, and `/p/pss-in-ai-age?open=ide-web` to open. The agent first tried
  `wpk start` through Bash (refused); the guide now says to use `/start`.
- 2026-12-11: §7 built, with tests (`test_sent_while_it_answers_goes_next`,
  `test_ask_holds_what_changes`, `test_ask_parses_as_written`,
  `test_the_persons_notes_are_in_the_primer`, the `/start` refusals,
  `test_repos_and_context`). No settings page for `console.md` yet: edit the file.
- Left: try it in the running dash (restart it): the switch, the model picker, the
  new tab and the pop-up note. The clone-recovery keep/discard command waits on
  docs/clone-recovery-plan.md.
