# Studio v2: working with a packet interactively

Started 2026-10-31. Status: **decisions confirmed (§9); V0 and V1 done; V2 next.**
This file is the design and the tracker: a fresh session should
be able to pick up from it alone. Tick tasks as they finish and add a line
to the status log (§12).

It refocuses the studio of `docs/interactive-tasks.md` ("v1 design") and
`docs/studio-plan.md` ("v1 plan", P0–S3 built). What it supersedes:

- v1 design §3 (the canvas at the centre) and §11's "no code editor, no
  file tree": v2 has both.
- v1 plan S4–S8 (comments on every kind, decks, research, export): shelved
  until v2 is in use (§8).
- v1 plan D11 (vendored JS committed): replaced by V0 (§7).

## 1. What changes, and why

The v1 studio was a research and visualization canvas. What is missing
day to day is lighter: **an interactive way to work with a packet's
contents when heavy code editing isn't needed** — read and edit files,
talk to a live agent, comment on documents, look at results — without
starting VS Code, and inside the board, so wpk sees what was done.

The first workflow it serves is **planning**. Today that is a batch step
(`wpk instruct --template plan-only`, `prompts/instruct-plan-only.md`): it
writes `state/outline.md`, `state/notes/<item>.md` and
`state/questions.md`, stops, and each round of feedback costs another
step. Most of the time planning should be a conversation. Doing it in the
studio also lets wpk shape the plan into something it can act on (§6),
rather than free text it only displays (`dash/plan.py`).

Other workflows that fit: reviewing a step's output and steering the next
one, small fixes, looking at data (the v1 tables and charts), writing a
report.

## 2. Layout

```
┌─ files ─────────────┬─ tabs ─────────────────────────────────┬─ agent ───────────────┐
│ ▾ Packet            │ [outline.md] [notes/3.md] [cli.py] [▦] │ claude ▾  ● live       │
│   card.wp.md        │                                        │                        │
│   ▾ state           │  ## 3 Parser                           │ > split item 3 into    │
│     outline.md  ●   │  - [ ] 3a tokenizer   ┃ comment: why   │   tokenizer and AST    │
│     questions.md 2  │  - [ ] 3b AST         ┃ not reuse lex? │ ● edited outline.md    │
│     notes/          │                                        │                        │
│   ▸ steps (ro)      │                                        │                        │
│ ▾ src/              │                                        │                        │
│   cli.py            │                                        │ [ message …          ] │
├─────────────────────┴────────────────────────────────────────┴────────────────────────┤
│ plan: 7 items · 2 children · 1 item without checks · 2 open questions · ~$4  [Start…] │
└───────────────────────────────────────────────────────────────────────────────────────┘
```

- **Files** (§3), **tabs** (§4), **agent** (§5), and a **plan bar** (§6)
  that opens into the plan panel.
- Panes resize and collapse; the layout is kept per packet in `.studio/`
  as v1's canvas state is.
- On a phone: one pane at a time, tabs for files / document / agent.

## 3. The file tree

The tree is the **packet folder** (`layout.packet_folder`): for the root
packet, the folder holding the card and `.work-packet/`; for a child
packet, its `runs/<wpid>/work/`.

**`.work-packet/` is shown as its own section, "Packet", at the top**,
highlighted, with the run's files laid out by meaning rather than raw
paths:

| Shown as | On disk (`.work-packet/…`) | Access |
|---|---|---|
| Card | `../<name>.wp.md` | edit |
| Plan: outline, questions, notes | `runs/<wpid>/state/outline.md`, `questions.md`, `notes/` | edit (you and the agent) |
| Inputs | `runs/<wpid>/state/` other files | edit |
| Steps | `runs/<wpid>/steps/NNNN/` (prompt, summary, report) | read-only |
| Children | `runs/<child>/` each, with its own Plan and Steps | read-only (open the child's studio to edit) |
| Mailbox, journal, status | | hidden (shown on the packet page) |

Badges: unsaved, changed by the agent since you looked (●), open comments
or questions (a count), changed outside the studio.

Hidden from the tree by default (a toggle shows them): `.git`, `.studio`,
`packages`, `node_modules`, `__pycache__`, the same list as
`studio/watch.py:EXCLUDE`.

**Write access to `.work-packet/` changes.** Today the studio's agent may
not touch `.work-packet/` at all (`pathhook.py`), and the studio's model,
watcher and data code skip it (`studio/model.py:185`, `watch.py:18`,
`data.py:83`). v2 opens exactly the open packet's `state/` and the card to
writes, by you and the agent; everything else there stays read-only.
The watcher learns to watch `state/` so edits to the plan are credited.

## 4. Tabs: an editor and viewers

Every file opens in a tab, with a viewer chosen by kind (v1's
`studio/kinds.py` registry, extended):

| Kind | Viewer |
|---|---|
| Any text file | **CodeMirror 6**: syntax highlighting (Python, Markdown, YAML, TOML, JSON, shell, SystemVerilog where a grammar exists), search, save with a sha check (v1's `markup.edit` `Stale` rule: a file changed under you is never overwritten; you get a merge view) |
| Markdown | **Rendered ⇄ source** toggle. Rendered has doc markup (comments, suggestions) as today; source is CodeMirror with comments shown in the gutter |
| Outline (`state/outline.md`) | Markdown, plus the plan tree beside it (§6) |
| Tables, charts, images | v1's viewers, unchanged, now in a tab instead of on the canvas |
| Binary, large (> 2 MB) | a summary and "Open in VS Code" |

- **Two up** (v1) stays: any two tabs side by side.
- **Open in VS Code** on every tab, on the same workspace (`dash/ide.py`).
  The studio's watcher credits those edits to you (v1 §5.5).
- No git UI, no multi-file refactoring, no debugger, no language server.
  When you need those, it's VS Code.

## 5. The agent pane

Two modes, picked per session from the pane's menu:

**Terminal (default): the real CLI.** `claude` or `codex` runs
interactively in a server-owned pty (`dash/shells.py`'s pattern: it
outlives the socket, so a closed tab doesn't kill the session), shown with
xterm.js (already vendored), in the packet folder, with:

- the project's settings and permissions, and wpk's hooks for Claude
  (`harness/claude.py:hook_settings`: notes, path and context hooks fire in
  interactive mode too);
- a **skill**, `wpk-studio`, shipped in the wpk package, that teaches the
  agent the infrastructure: the packet layout and what it may write
  (§3), the plan format and its fields (§6.1), how comments are stored and
  answered (doc markup), the `wpk studio …` and `wpk` commands it can run
  (status, query, look), and how the session ends (§5a). For Claude it is
  put where the session finds skills (a plugin or `--add-dir` on the
  session; to check in V2); for Codex, in its skills directory or as
  `AGENTS.md` text. The same skill can be registered under ivpm's
  `agent.skills` entry point, so a person's own Claude Code in the packet
  gets it too. A one-line start message in the session names the packet
  and points at the skill;
- your own login for the CLI, as in a shell.

Why default: Codex works with no adapter work (`harness/codex.py` is
unverified, has no resume and no cost), and you get the tool as you know
it, slash commands and plan mode included.

**Turns: v1's structured mode.** One `claude -p --resume` per message
(`dash/agent.py` studio mode), streamed as text with a line per tool call.
Kept because it gives cost per turn and cards for what changed; Claude only.

**How wpk sees the session either way:**

- files: the watcher credits each change to you or the agent (v1);
- for Claude: the hooks; at close, the session's transcript JSONL (from
  `~/.claude/projects/…`, found by session id) is copied into the step
  with its cost; for Codex: its session log where it keeps one, else the
  pty's scrollback;
- the session is recorded as one step at close (v1's `record_step`).

**The agent must be interactive.** There is no batch fallback in the
studio: the turns mode below is still a live conversation.

**Comments to the agent.** "Ask" on a comment or on a file's open comments
types a message into the session ("Address the open comments in
`state/outline.md`: …", with the comment text and its line) in terminal
mode, or sends it as the next turn in turns mode. A note queued from
elsewhere on the board reaches a Claude session through the notes hook.

## 5a. Leaving the studio

Two ways out, both from the header (and `wpk studio close`):

- **Save and close.** Unsaved tabs are saved (or you discard them, per
  file), the agent session is ended, and the session is recorded as one
  step with its summary (drafted, editable). The take is released and the
  packet is **held** (PAUSED, reason `held`): the runner leaves it alone
  until you open the studio again or resume it. This is the normal end of
  a planning sitting that isn't finished.
- **Hand off.** The same, then the packet goes to the runner. When the
  plan has fields that act (§6.1), hand-off is **Start run** (§6.3):
  children spawned, permissions granted. Without them it is v1's "hand it
  back to the runner".

Closing the browser tab is neither: the studio stays open (and the
terminal session alive) until you come back, or until an idle limit
(`[studio] idle_hours`, default 24) saves and closes it.

## 6. Planning

### 6.1 The plan wpk can act on

The plan stays `state/outline.md`, the nested checklist batch steps already
read (`prompts/protocol.md` "Working through a plan"), so a plan made in the
studio runs with no new step logic. It gains **optional per-item fields**,
written as indented `key: value` lines under the item (as the plan-only
template's goal/refs/checks are now, made regular):

```markdown
- [ ] 3 Parser
  goal: parse the register DSL into the AST in docs/ast.md
  checks: pytest tests/test_parse.py > logs/parse.log 2>&1
  - [ ] 3a Tokenizer
    size: S
  - [ ] 3b AST and errors
    after: 3a
- [ ] 4 Bus model
  as: child                 # its own packet, not steps here
  model: sonnet
  needs: [verilator, make]  # Bash commands to allow
  after: 3
```

| Field | Meaning | What wpk does with it |
|---|---|---|
| `goal`, `refs`, `checks` | as today | shown; an item without `checks` is flagged |
| `size` | S / M / L (steps) | the cost estimate |
| `model` | the model for the item's steps | the step's model when the item is active |
| `as` | `step` (default) or `child` | `child`: spawned as a packet at start, its outline seeded from the item's sub-items and note |
| `after` | ids it depends on | order; parallel children when independent |
| `needs` | Bash commands | gathered into one permissions prompt at start |

`dash/plan.py:parse` reads the fields; unknown keys are kept as text.

### 6.2 The plan panel

Opened from the plan bar. Live as you or the agent edit the outline:

- the tree (`dash/plan.py`, as on the plan page), with each item's fields;
- **checks**: items with no checks, unknown `after` ids, cycles, a
  `child` item with no goal, the outline over its 4 KB budget;
- **open questions** from `state/questions.md`, answerable in place (the
  answer is written under the question);
- **what starting does**: steps in this packet, children to spawn, the
  permissions to grant, a rough cost from `size` and the project's history
  of cost per step (`history.steps`).

### 6.3 Start a run from the plan

**Start run…** (the panel's button, and **Hand off** when the plan has
acting fields, §5a) shows that summary, then:
grants the permissions you accept, spawns the `child` items (the spawn
record carries the item id, which closes the gap in plan-tree.md
"Children"), closes the studio (recording the session as a step) and
hands the packet to the runner with the plan as its outline.

### 6.4 Starting to plan

- **New plan** on a project's Overview: makes a packet (from a starter),
  opens its studio with the agent primed to plan, and the Plan section
  open. This answers v1 design §13's "studio without a packet".
- **Plan** on an existing packet: opens its studio on the outline.
- The batch `plan-only` template stays for people who want it.

## 7. JavaScript: fetched by ivpm, built, not committed (V0)

- `tools/vendor/package.json` stays the list of JS packages (Vega,
  Mermaid, Excalidraw, xterm, and now CodeMirror 6). `ivpm.yaml`'s
  `default-dev` imports it with the `package.json` source, so `ivpm
  update` installs them into `packages/node`, locked in
  `packages/package-lock.json`. No `npm ci` by hand.
- `tools/vendor/build.mjs` bundles from there into
  `src/work_packet/dash/vendor/` with esbuild (CodeMirror needs bundling:
  it is ~15 ESM packages importing each other by bare name, which the
  board's `script-src 'self'` CSP can't serve as they are).
- **`dash/vendor/` is no longer committed** (11 MB today): it is
  gitignored build output. `git rm --cached` the current files.
- The wheel still needs the bundles in its package data. How a release
  and a plain `pip install` from a checkout get them is open (§11),
  possibly through `ivpm_build`.
- Without a build, the dash still runs: a page that needs a missing
  bundle says "JS not built: run `node tools/vendor/build.mjs`" instead of
  failing; `tests/test_studio_vendor.py` skips with the same message.

## 8. What we keep, change, shelve

| From v1 | In v2 |
|---|---|
| Take/release, studio held as PAUSED `studio` | keep |
| Recording the session as one step, close summary | keep; add the CLI transcript (§5) |
| Watcher, "changed by you" | keep; add `state/` (§3) |
| Doc markup | keep, in rendered Markdown tabs; comments also in the CodeMirror gutter |
| Versions and the strip | keep, collapsed by default |
| Kernel, tables, charts | keep, as tab viewers |
| Renders, `wpk studio look`, checks | keep for charts and pages; not needed for planning |
| Canvas, pins, cards | the canvas becomes "tabs"; pin = open a tab; cards stay in turns mode only |
| `/sc/` content origin | keep |
| S4–S8 | shelved; revisit after V4 |

## 9. Decisions (assumed until you confirm)

| # | Decision | Status |
|---|---|---|
| E1 | One studio: a packet workbench; planning is its first workflow, not a separate tool | confirmed 2026-10-31 |
| E2 | `.work-packet/` shown as a "Packet" section; the open packet's `state/` and the card writable | confirmed 2026-10-31 |
| E3 | CodeMirror 6 as the editor, not Monaco | confirmed 2026-10-31 |
| E4 | JS fetched by ivpm, bundled by `build.mjs`, not committed | confirmed 2026-10-31 |
| E5 | The agent is always interactive: the real `claude`/`codex` CLI in a pty by default, v1's turns as the second mode; a `wpk-studio` skill teaches it the infrastructure | confirmed 2026-10-31 |
| E6 | The plan stays `state/outline.md`, with optional per-item fields | confirmed 2026-10-31 |
| E7 | The plan drives the run: `as: child` items are spawned at start, `needs` granted, `model` used | confirmed 2026-10-31 |
| E8 | Two exits: **save and close** (recorded, packet held) or **hand off** (recorded, to the runner; Start run when the plan acts) | confirmed 2026-10-31 |

## 10. Phases

| Phase | What | Est. | Depends on |
|---|---|---|---|
| V0 | JS through ivpm; stop committing `dash/vendor/`; CodeMirror bundle | 1 | – |
| V1 | Three-pane shell, file tree with the Packet section, tabs, CodeMirror editing, save with sha check | 3 | V0 |
| V2 | Terminal agent mode (claude, codex), primer, comments to the agent, transcript at close | 3 | V1 |
| V3 | Outline fields in `plan.py`, the plan panel and checks, questions answered in place | 3 | V1 |
| V4 | New plan, Start run (spawn with item ids, permissions, model per item) | 3 | V2, V3 |

### V0: JS through ivpm

- [x] `package.json` source for `tools/vendor/package.json` in
  `default-dev` (dep `wpk-vendor-js`); ivpm installs into
  `packages/node/node_modules` and links `./node_modules` to it (now
  gitignored). `build.mjs` looks in `$WPK_NODE_MODULES`, then there, then
  `tools/vendor/node_modules`, and passes it to esbuild as `nodePaths`.
- [x] CodeMirror 6 as `entries/codemirror.js` (core, Markdown, Python,
  JSON, YAML, legacy modes for shell/TOML/Verilog/C/diff/CMake, search,
  merge; `languageFor(name)`): 0.74 MB, budget 0.8 MB.
- [x] xterm.js moved from hand-copied files at `dash/vendor/` to the
  `term` lib (`vendor/term/`, copied by `build.mjs`, served through the
  manifest; removed from `app.STATIC`; `compose.html` updated).
- [x] `src/work_packet/dash/vendor/` gitignored and untracked; the stale
  `tools/vendor/package-lock.json` removed (ivpm keeps its own lock).
- [x] Unbuilt: `vendored.built(lib)`, `vendored.NOT_BUILT`; chart frames
  show it as a problem, the shell isn't offered, vendor tests skip.
- [x] `tools/vendor/README.md`: the new flow.
- Check: a fresh `ivpm update` and `node tools/vendor/build.mjs` give the
  same manifest as now (plus CodeMirror); full suite green.

### V1: shell, tree, editor

- [x] `studio/tree.py`: the tree, the Packet section's mapping (§3), the
  hide list, badges; `GET /p/<p>/<wpid>/studio/tree` (`?dir=` loads one
  folder directory, `?hidden=1` shows the hidden ones, read-only).
- [x] File read/write routes with sha check: `GET|POST …/studio/fs`
  (`tree.read`, `tree.save`); writes allowed by §3's table only; a stale
  save is a 409 carrying the file's text and sha now.
- [x] Watcher and pathhook: `state/` is watched as `wp:state/…`
  (`Watcher(extra=)`, `model.watcher`); the card is in the folder and was
  already watched. `WPK_PROTECT_ALLOW` is now a list: the open packet's
  `state/`, plus a child's `work/`. The primer tells the agent the plan is
  writable.
- [x] Page: three panes (`studio_files.js` for the tree and editor tabs,
  `studio_edit.js` wrapping CodeMirror; a textarea if it is not built),
  tabs, rendered ⇄ source for Markdown, merge view on a stale save (Save
  mine / Take theirs), unsaved markers and a leave-page warning.
- [x] Tests: `tests/test_studio_tree.py` (tree mapping, write permissions,
  stale save, watcher, path hook, routes); `test_live_tree_and_editor` in
  `tests/test_studio_live.py` (`WPK_LIVE=1`).

How paths look (`studio/tree.py`): folder files by their relative path;
the packet's own as `wp:card`, `wp:state/…` (edit), `wp:steps/…`,
`wp:child/<wpid>/state|steps/…` (read). Tabs, frames, markup and `/file`
take either. Not done in V1, moved on: comments in the CodeMirror gutter
(§4) and "Open in VS Code" per tab go with V3; a rendered card tab does
not reload when the card changes (its source tab does).

### V2: terminal agent

- [ ] Agent pty per studio (claude or codex), started in the folder with
  wpk's hooks for Claude; survives the socket; stopped at close.
- [ ] The `wpk-studio` skill (packaged; `agent.skills` entry point), and how each CLI is pointed at it.
- [ ] "Ask" types into the session; notes hook for queued notes.
- [ ] Save and close / Hand off (§5a), the idle limit.
- [ ] At close: find and copy the transcript; cost for Claude.
- [ ] Tests with a fake CLI in the pty; a live check with sonnet.

### V3: plan panel

- [ ] `plan.parse` reads fields; checks (§6.2); round-trip test on the
  existing outlines in `~/.work-packet` projects.
- [ ] Panel and plan bar; questions answered in place.
- [ ] Cost estimate from `size` and `history.steps`.

### V4: new plan, start run

- [ ] New plan on the Overview (starter, primer, Plan open).
- [ ] Start run: summary, permissions, spawn `child` items with `item:` on
  the spawn record, model per item in the executor, hand to the runner.
- [ ] `prompts/protocol.md`: the fields, so batch steps keep them.
- [ ] Exit check: plan a small real change interactively with sonnet and
  run it.

## 11. Open questions

- **Bundles in the wheel and in source installs.** With `dash/vendor/`
  uncommitted, a release must build it (CI with Node), and `pip install`
  from a checkout needs either Node or a prebuilt bundle. Maybe
  `ivpm_build` runs `build.mjs` as part of the Python build. To work out
  in V0.
- **Codex specifics.** Where Codex keeps its session logs and cost, and
  whether a primer can be given to it at start (no system-prompt slot in
  `harness/codex.py`).
- **Hooks in interactive Claude.** Confirm the notes and path hooks behave
  the same in an interactive session as in `claude -p` (V2).
- **Who may open the terminal.** It runs commands as the board's user,
  with the CLI's permission rules. Same trust as the board's shells
  (`dash/shells.py`); confirm that's acceptable for shared boards.
- **Several studios at once.** One per packet; each with its own pty. A
  limit like `dash/ide.py`'s LRU?

## 12. Status log

### 2026-10-31
- Design written after revisiting the studio: a packet workbench, planning
  first; `.work-packet/` shown as its own section; vendored JS to come
  from ivpm and no longer be committed (E1, E4 confirmed; E2 in part).
- Later: E2, E3, E5–E7 confirmed; E5 adds the `wpk-studio` skill; E8
  (save and close, or hand off) added.
- V0 done (tasks above). Full suite 1072 passed, 10 skipped with a build;
  the dash and studio tests also pass with no build (skips, no failures).
  Rebuilt Vega/Draw chunks have new hashes (transitive versions now come
  from ivpm's unlocked-in-git install): same direct versions. Open:
  reproducible transitive versions and bundles in the wheel (§11). Not
  committed. Next: V1.
- V1 done (tasks above). Full suite 1080 passed, 11 skipped; live tests
  (`WPK_LIVE=1 tests/test_studio_live.py`) 4 passed with a real browser.
  Baselines written before V1 lack `wp:` paths: such a session's record
  leaves the plan's changes out rather than listing all of `state/` as
  new. Not committed. Next: V2 (terminal agent, skill, the two exits).
