# A wpk extension for VS Code

Status: proposal (2026-11-06). Nothing built. This doc replaces the extension sketches in
ide.md:310-314 (I4), product.md:587-602 (§10.3), ergonomics.md:158-167 and
roadmap-v2.md:352 ("Later").

## Why now

VS Code, mostly the web build that wpkd serves under `/ide/<key>/`, is becoming the place
where a person works on a packet. Today wpk only *launches* the editor (vscode-plan.md V0–V5)
and *watches* what happens in it (vscode-monitor-plan.md S1–S6). Inside the editor
nothing knows it is in a packet. The person has to switch to the board tab to learn:

- what state the packet is in,
- what the agent is working on, and against which plan,
- whether anything (this packet or another) needs them,
- how to hand the work back to an agent.

An extension closes that gap. It covers two kinds of work:

1. **Dash visibility.** Notifications, the Needs-you inbox, and overall metrics such as spend
   and running/failed counts.
2. **The current packet.** Status front and centre, the plan in a side view, the task and step
   history, help preparing a hand-off, and one-click key operations.

## What we have today

| Area | Today | Ref |
|---|---|---|
| Launch | Web VS Code (`code serve-web` or `openvscode-server`) per target, proxied by wpkd; desktop `vscode://` links; farm-hosted IDE jobs over tcp-token or mTLS | vscode-plan.md, scheduler.md:529+ |
| Extensions dir | One shared `--server-data-dir $WPK_HOME/ide/data` for every server | dash/ide.py:139 |
| Injection | Proxy injects `ide_forward.js` and turns workspace trust off. The legacy layout gets a `.code-workspace` with `WPK_*` terminal env and `wpk:` tasks. **The packet layout gets nothing** (plain folder) | dash/ide.py:40, ide.py:135-206 |
| Packet identity | Server env `WPK_IDE_LAUNCH`/`WPK_IDE_KEY`; `opens.jsonl`; `card.find_up()` walks up to `<dir>/<basename>.wp.md` | ide_launch.py:32, card.py:403 |
| Agent → dash | `/wpk-checkpoint` skill (runs `wpk checkpoint`); the session collector reads Claude/Codex transcripts; the scribe drafts a checkpoint when a session goes idle | skills.py, ide_sessions.py, scribe.py |
| Plan | `state/outline.md` (nested checklist with ids and `[ ] [>] [x] [-] [+] [~]` markers); parser and version history in `dash/plan.py`; page `/p/<project>/<wpid>/plan` | plan-tree.md |
| Interactive plan | The session collector already tags `TodoWrite`/`TaskCreate`/`TaskUpdate` as PLAN events | ide_sessions.py:59 |
| Machine API | Almost none. `POST /console/cmd` (JSON, drives show/pause/resume/note/handoff/answer/…); `/sched.json`; checkpoint draft. Everything else is HTML, refreshed by a ~10 s whole-page poll. No event stream | dash/app.py:551,990; dash/live.js:22 |
| Data | `dash/data.py` `overview()`, `card()`, `packet()`, `tasks()`, `live()` and `dash/tokens.py` already return dicts; nothing serves them as JSON | dash/data.py:245-1286 |
| CLI JSON | `--json` on `start`, `stats`, `card show/list`, `history list`, `doctor`, `sched`, `ide`. **Not** on `show`, `ps`, `log`, `report` or `seen` | cli.py |
| Auth | Unix socket `$WPK_HOME/run/wpkd.sock` (0700) and loopback are trusted as the user. A POST needs Origin plus `x-csrf-token = HMAC(server.secret,"csrf")`; `server.secret` is a 0600 file, so a same-user process can compute the token | dash/guard.py, dash/server.py |
| Notifications | None pushed anywhere. Attention exists only as the board's Needs-you column and attention list | data.overview() |
| Plugins | Dash plugins mount routes at `/x/<name>/` | dash/panels.py |

**What this means:** the data model is rich and already in dict form. What's missing is (a) a
JSON and event API over it, and (b) a way to get the extension into the editor and tell it
which packet it is in. The extension itself is the easy part.

## Where the extension runs and how it talks

- **Extension kind:** a *workspace* extension (`"extensionKind": ["workspace"]`). It runs in the
  remote extension host, which for web VS Code and Remote-SSH is the machine holding the
  packet files, usually the same machine as wpkd.
- **Two data sources, files first:**
  - **Files.** Card (`*.wp.md`), `status.md`, `state/outline.md`, `journal.jsonl`,
    `steps/NNNN/`. Watching them with `vscode.workspace.createFileSystemWatcher` gives live
    packet status and plan updates with no daemon. This follows ergonomics.md:182 ("extension
    reads files first").
  - **wpkd over `wpkd.sock`.** For cross-packet information (inbox, metrics, notifications)
    and for actions, so all writes stay on one path that wpkd already guards and journals.
    Node's `http` speaks to a unix socket directly; no port or token handling is needed.
- **Telling the extension where wpkd is (decided):** whoever starts the editor server passes
  the address in the server env, next to `WPK_IDE_LAUNCH`, and the extension host inherits it.
  The extension never goes looking for wpkd.
  - Local servers (`dash/ide.py`) get `WPK_DASH_SOCK`.
  - Farm IDE jobs: `sched/ide_job.py` already works out the shared `$WPK_HOME` (`home`, :207)
    and writes launch records there, so it can read `server.json` and export `WPK_DASH_URL`.
  - Auth for a farm job is still open. The network listener wants a login cookie, so issue a
    token for each launch and pass it as `WPK_DASH_TOKEN`; don't hand the extension
    `server.secret`. One assumption needs checking: the proxy connects *from* wpkd *to* the
    exec host, and connections the other way may not be open.
  - The file watchers work regardless, as long as the packet is on a shared filesystem.
- **Finding the packet:**
  1. `WPK_WPID`/`WPK_PACKET` in the extension-host env;
  2. otherwise `card.find_up` logic over each workspace folder;
  3. otherwise ask wpkd, using `WPK_IDE_KEY` → `opens.jsonl`.

  If none of these finds a packet, the folder isn't a packet and only the dash features show.
- **Install:** wpkd copies or `--install-extension`s a bundled `.vsix` into
  `$WPK_HOME/ide/data/extensions` before starting a server, versioned with the wpk package.
  That settles vscode-plan.md open question 2 for *our* extension. Desktop users get the same
  `.vsix` (`wpk ide --install-extension`, or later the marketplace).

## The packet view (the main ask)

**When VS Code opens on a packet, current status is front and centre; the plan the agent works
against sits in a side view.**

### 1. Packet Status, front and centre

**Placement (decided): the sidebar.** A `wpk` view container holds **Status** (a webview
view) at the top and **Plan** (a tree) below it. Steps and the dash views come after those.
- **Front and centre:** when the extension activates in a packet folder, it reveals the
  container and focuses Status. Turn this off with `wpk.revealOnStart`.
- **Narrow width:** Status is compact. The log tail and the full answer form open in an
  editor tab through "Expand" (the same webview, in a panel), so the sidebar stays readable.
- **Room for both:** Status and Plan can go side by side with the Explorer, either through
  the secondary sidebar, if the contribution point allows it, or by the user dragging the
  container there once. VS Code remembers the placement.

The Status view answers "what's going on":

- **Headline:**
  - title,
  - state chip (running, waiting, needs-you, paused, done, failed),
  - owner (agent or you, with a lock icon while you hold it),
  - current step N and elapsed time,
  - spend for this packet.
- **Needs you:** open questions with an answer box and a "take recommendations" button,
  pending approvals, and failure summaries.
- **Now:** the active plan item (`[>]`), the last few journal entries or the step summary,
  and for a running step a live tail of its log.
- **Last hand-off:** what the agent was told to do, from the last `sent`/`handoff` card entry.
- **Actions** (state-dependent buttons): Pause, Resume, Take, Hand off…, Note, Checkpoint,
  Open on board.

The view reads files and refreshes on file-watch events. Clicking an action calls wpkd.

The **status bar** holds a compact echo, which ergonomics.md and packet-ux.md:430 already
sketch: `$(lock) uart-overrun · agent · step 12 · item 4b · $1.84`. Clicking it reveals the
Status view. The colour changes when the packet needs you.

### 2. Plan, a side view

A **Plan** tree view in a wpk activity-bar container. A secondary-sidebar placement can come
later.

- **Source:** `state/outline.md`, parsed with the same rules as `dash/plan.py`
  (nested and inline sub-items, ids, markers). Port the parser to TS, or have wpkd serve the
  parsed tree. Parser drift is a real risk, so serve it (`GET /api/v1/packet/<wpid>/plan`)
  and use the TS port only as the offline fallback.
- **Display:**
  - The icon reflects the marker; `[>]` is shown as a spinning or highlighted item, and its
    path auto-expands while done subtrees collapse, as on the board's plan page.
  - Hover shows the steps that worked on the item (memento `item:`) and their cost.
  - Click opens `outline.md` at that line.
- **Live:** a file watcher on `outline.md`, with a brief highlight on items that change
  ("4b → done").
- **Interactive sessions:** when *you* drive Claude Code in the IDE there may be no
  runner outline. The collector already sees `TodoWrite`/`TaskUpdate` events in the session
  transcript. Show them as a second root, "Session todos", so the plan view is useful either
  way. If the session uses `/wpk-checkpoint --tick`, those ticks land in the real outline.
- **History:** a "Compare with step N…" command opens a diff of
  `outline.md` versions (`plan.versions`) in VS Code's diff editor.

### 3. Steps and tasks

A **Steps** tree under the same container: tasks (split at new-instruction hand-offs, per
`data.tasks`), then steps under each. Each step has state, duration and cost. Actions:

- open the summary,
- open the transcript (render `transcript.jsonl` as Markdown in a read-only virtual document,
  `wpk-step:` scheme),
- **Review changes since this step**, using the multi-diff editor against the step's recorded
  base (product.md §10.3 "Review"),
- **Open at step N.**

### 4. Hand-off preparation

The weakest part of the flow today. Handing work back to an agent means writing a
new-instruction message on the board without the editor's context. In the extension:

- **"Hand off to agent…"** opens a Markdown draft document (a `wpk-handoff:` untitled doc,
  saved under `state/` as the board already does). It is pre-filled with:
  - the scribe or checkpoint draft (`POST …/checkpoint/draft`): what you did this session,
    and next steps,
  - the plan's open items, with checkboxes to keep or drop,
  - **context you pick in the editor**: the commands "Add selection to hand-off", "Add file",
    "Add diagnostics/problems" and "Add terminal output" add fenced snippets with paths and
    line numbers,
  - the uncommitted diff summary, if the packet is in git (packets need not be).
- **Pre-flight checks** before sending: unsaved files, files still open read-only, open
  questions unanswered, an outline with no open items.
- **Send** runs `wpk next -f <draft>` or `handoff` through wpkd, releases ownership, and the
  status panel flips to "agent · queued".
- **Ownership in reverse:** "Take" acquires the packet. If an agent step is running it offers
  pause-then-take, so you don't edit under a running agent. The runner already sets
  `files.readonlyInclude`; the extension makes that state visible.

### 5. Automation of key operations

Command-palette commands (`wpk.*`), mostly thin calls to wpkd:

| Command | Backing |
|---|---|
| Pause / Resume / Wake | `/act` or console |
| Take / Release | `wpk take/release` |
| Answer question(s), Take recommendations | `/act answer`/`recommend` |
| Add note (`--wake` option) | `/act note`; the selection becomes the note body |
| Checkpoint (draft, edit, commit, tick items) | checkpoint draft + `wpk checkpoint` |
| Hand off… | §4 |
| Run step / start job | `/p/<project>/run`, sched |
| New packet from this folder or branch | `/new` (JSON) |
| Open on board | `wpk url` + path |
| Continue the runner's conversation | `claude --resume <sid> --fork-session` in a new terminal, with `WPK_*` env (roadmap-v2 M2) |

Also:

- **Terminal env:** use `EnvironmentVariableCollection` to set `WPK_PROJECT/WPID/PACKET/WORK`
  in every terminal. This fixes the packet-layout gap (no workspace file, so no env) without
  writing files into the packet.
- **Task provider:** a `wpk` task type with show, log, check and step, replacing the
  workspace-file tasks.

## The dash view

A second section of the wpk container, present in any folder:

- **Needs you:** the attention list from `data.overview()`, grouped by kind (needs, failed,
  trouble, stalled, stuck, unread). Click opens that packet. If it is in this workspace, the
  status panel opens; otherwise a new IDE window opens (or the board page).
- **Packets:** my packets by board column, with filter and search.
- **Metrics:** a small webview or tree with today's spend against the quota, running/queued
  counts (`/sched.json`) and a spend sparkline. Keep it light; the board's `/stats` remains
  the full view ("Open stats on board").
- **Notifications:** `vscode.window.showInformationMessage` / warning, with action buttons
  ("Answer", "Open", "Dismiss"). The triggers:
  - a packet moves into needs-you,
  - a step fails,
  - a run finishes unread,
  - a child request completes.

  They are rate-limited and per-kind configurable. Web VS Code shows these in-page; the
  browser tab title badge (`(2) …`) is a cheap extra.

This makes VS Code the first real *push* attention surface. collaboration.md:199 lists it as
"later", and nothing else pushes today.

## Server-side prerequisites

The extension depends on these, and the board and console benefit too:

1. **JSON API `/api/v1/` over existing dicts** (dash plugin route or core). Each endpoint
   returns the dict as-is: `overview`, `packets`, `packet/<wpid>` (= `data.packet`),
   `packet/<wpid>/plan` (parsed tree), `packet/<wpid>/tasks`, `spend`. Same guard, read-only
   for non-owners.
2. **Event stream `/api/v1/events` (SSE).** Emit on journal appends, status changes,
   attention changes and question creation. This also lets `live.js` drop its 10 s full-page
   poll. Start simple: wpkd already ticks, so diff the overview each tick and emit
   changes.
3. **JSON actions.** Accept JSON (with the CSRF header) on `/act`, or document
   `POST /console/cmd` as the action API. Requests on the unix socket skip the CSRF and Origin
   checks: a 0700 socket is only reachable by the owner.
4. **`--json` on `show`, `ps`, `log`, `report`, `seen`.** The fallback when wpkd is down, and
   generally useful.
5. **Install hook:** place the bundled `.vsix` into `ide/data/extensions` on server start,
   and set `WPK_DASH_SOCK` (and for farm jobs, `WPK_DASH_URL` + token) in the server env next
   to `WPK_IDE_LAUNCH`.
6. **Packet env for the packet layout:** pass `WPK_WPID`/`WPK_PACKET` in the server env when
   the target is a packet, so the extension doesn't have to guess.

## Phasing

| Phase | Scope | Depends on |
|---|---|---|
| **E0** | Server: `/api/v1/` read endpoints over `data.*`; `--json` on `show`/`ps`; server env (`WPK_DASH_SOCK`, `WPK_WPID`); `.vsix` install hook with a hello-world extension that proves install, activation and socket reach in web, desktop and farm IDE | — |
| **E1** | wpk sidebar (Status view + Plan tree from files plus served parse), status bar, terminal env. **The thing asked for first** | E0 |
| **E2** | Actions: pause, resume, take, release, note, answer, checkpoint; Steps tree; open transcript and summary | E0 + JSON actions |
| **E3** | Hand-off preparation (§4) and Review since step N | E2, checkpoint draft |
| **E4** | Dash view: Needs-you, packets, metrics; SSE events and notifications. Move `live.js` to SSE too | SSE |
| **E5** | Session todos in the Plan view; "Continue runner conversation"; desktop install path | monitor commit, roadmap-v2 M2 |

Tooling: TypeScript, esbuild into one file, `@vscode/vsce` to package. The source lives in
`packages/vscode/` (or `src/work_packet/vscode/` so the `.vsix` ships in the wheel). Tests use
`@vscode/test-electron` for the extension and `tests/fake_ide.py`-style pytest for the API.

## Decisions

- **2026-11-06:** Status lives in the sidebar, not in an editor tab (see §1).
- **2026-11-06:** whoever launches the editor passes the wpkd address in env (see "Where the
  extension runs").
- **2026-11-06:** hand-off goes to the runner only. The interactive Claude Code session is not
  a hand-off target. Reasons it could become one:
  - continuing *in the same context window* turns out to matter more than the runner's
    record (journal, steps, cost per plan item, resumability);
  - there is no other path.
  Neither holds today: "Continue the runner's conversation" (E5) already gives the
  same-context path the other way round, and notes delivered by `ctxhook` reach a running
  agent without a hand-off.

## Open questions

1. **Plan parsing:** serve-only, or a TS port as well for offline? Served is the source of
   truth; a port is only worth it if packets are often opened with wpkd down.
MSB: serve-only
2. **Farm IDE job auth and reachability:** a token for each launch passed as
   `WPK_DASH_TOKEN` is the proposal. Can exec hosts reach wpkd's tailnet or network listener
   at all?
MSB: Assume we are working in a unified network environment one way or another (LAN, tailnet).
This likely needs some extensibility and configuration
3. **Claude Code extension and per-folder hooks:** does it honour them
   (roadmap-v2.md:186, collaboration.md:240)? If so, `ctxhook` notes can reach interactive
   sessions too.
4. **Multiple packets per window** (parent with child worktrees, vscode-plan.md open
   question 3): the status panel follows the active editor's packet, or is pinned to the root?
MSB: Let's assume (at least for now) one packet per workspace
5. **Distribution:** private `.vsix` only, or Open VSX later? It doesn't affect the design,
   but the publisher name and id need settling early (`work-packet.wpk`).
MSB: Published .vsix
