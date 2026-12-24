# VS Code sessions on the dashboard: implementation, test and doc plan

Source request: `vscode-monitor.md` (repo root). This file is the tracking
document. Update **Status** as each step lands, so a fresh session can pick up
from here alone.

## Status

> 2026-11-06, `collaboration-plan.md` C2: a session someone drives (VS Code or a
> terminal) now reads **waiting for you** when its turn ends, not "turn finished".
> Claude Code hooks in packet folders (`sessionhooks`, `hookcmd`) report turns,
> including permission prompts, and the sessions tables show them. Presence over
> S4b's push channel is now in the S4b checklist (2026-11-07, `collaboration-plan.md` C7e).

| Step | What | State |
|---|---|---|
| S0 | Spike: verify formats and link mechanisms on current harness versions, capture sanitized fixtures | local part done 2026-11-04; Codex items open (see Questions for the remote agent); fixtures move to S2 |
| S1 | Launch identity: launch id, env on the editor process, launch and open records | done 2026-11-04 (see S1 notes) |
| S2 | Normalizers: Claude JSONL and Codex rollout to session events and usage (pure, incremental) | done 2026-11-04 (see S2 notes) |
| S3 | Binder: process scan, attribution levels, allowlisted session store, retention | done 2026-11-04 (see S3/S4 notes) |
| S4 | Hosting: collector for the local backend (board thread) and the job backend (in `ide_job`) | done 2026-11-04 (see S3/S4 notes) |
| S4b | Optional push channel: in-job monitor → wpkd's existing listener, per-launch token | todo |
| S5 | UI: packet-page section, Overview entry, owner gate | done 2026-11-04 (see S5 notes) |
| S6 | Docs | done 2026-11-04 (see S6 notes) |
| S7 | Acceptance: live checks, downstream smoke checklist, handback note | local part done 2026-11-04: live Claude check passed, handback in `docs/vscode-monitor-results.md`; Codex live and farm smoke wait on the remote agent |

Notes:
- 2026-11-04: plan written. The base is local `main` (`d57fc2d`) plus uncommitted
  studio work. The request was written against `a6e2fff`. `dash/ide.py`,
  `dash/app.py` and `docs/vscode-plan.md` have changed since then, so
  re-check line references before each step.
- 2026-11-04 review answers:
  - Extension-host env inheritance: **yes**, confirmed by the user. S0
    still records the evidence.
  - Claude extension `entrypoint` and Codex keeping the rollout open:
    **unknown**, and still S0 items.
  - Linux-only `/proc`: acceptable for now.
  - Non-shared home: the user asked for a parallel monitor that channels back to
    wpkd. It was added as a `PushSink` (§2.4, S4b) behind a sink interface.
    The file sink stays the default, because the job backend already requires a
    shared home.

---

## 1. What exists today (findings)

**Launch path**
- `ide.resolve(t, repo, packet)` (`src/work_packet/ide.py:96`) returns an
  `Open` with `kind`, `path`, `project`, `wpid` and `owner`.
- `ide_open` (`dash/app.py:~1036`) calls
  `ide_backend.register(op.path, size)` (`dash/ide.py:~468`). That call stores only
  `target` (the abspath) and `size` under `$WPK_HOME/ide/servers/<key>/`. **The
  project and WPID are lost at this point.**
- The key is `sha256(abspath)[:12]`, which gives one server per target path.
  Two packets that open the same path share one server: a packet-layout folder
  holding several runs, or a shared legacy `plain` clone. Nothing records which
  packet opened it.
- **Local backend:** `Backend._start` runs `Popen(argv, start_new_session=True)`
  with no `env=`. It writes `serve.pid`, and `_adopt` re-attaches after a board
  restart.
- **Job backend:**
  - `JobBackend._start` calls `sched.ide.request(...)`. The dispatcher's `_ides`
    then submits a `Task` whose `env` is unused, and the LSF ref ends up in
    `JobRecord.ref`.
  - `sched/ide_job.py` runs on the exec host. It writes `endpoint` (`host:port`)
    and deletes it on exit.
  - When the job ends, its record is removed. **No per-key job or host history
    is kept.**
- **Workspace env:**
  - `WPK_PROJECT`, `WPK_PROJECT_DIR`, `WPK_WPID`, `WPK_PACKET` and `WPK_WORK`
    reach integrated terminals only, through
    `terminal.integrated.env.linux` in workspace files.
  - Folder, clone, worktree and plain targets get none of them. That covers
    every packet-layout packet.
  - The extension host gets nothing.

**Harness data**
- Today nothing reads interactive transcripts.
- The step adapters are references to reuse:
  - `harness/claude.py:parse`: dedupes assistant usage by `message.id` and
    keeps a `tail` for runs killed before their `result`.
  - `harness/codex.py:parse`: the `--json` event stream, not rollouts.
  - `toolcost.py`, `dash/tokens.py:calls`.
- The scheduled-step ledger is recomputed from `steps/<n>/meta.json`
  (`sched/budget.py:ledger`). Interactive data must stay out of it.

**Observed on this machine** (Claude Code 2.1.280, codex-cli 0.147.0)
- `~/.claude/sessions/<pid>.json` maps a live **pid to its sessionId**. It also
  holds `cwd`, `entrypoint`, `kind`, `status` (`idle` or `busy`), `procStart`
  (pid-reuse guard) and `updatedAt`. This is the verifiable process-to-session
  link for Claude.
- Claude transcript `entrypoint` values seen so far are `cli` and `sdk-cli`. The
  VS Code extension's value is still to be confirmed in S0.
- A Codex rollout `session_meta` has `id`, `session_id`, `cwd`, `source`,
  `originator`, `cli_version` and `thread_source`. The events include
  `turn_context`, `event_msg/{task_started, task_complete, token_count,
  user_message, agent_message}` and `response_item/{function_call, message}`.

**Board plumbing**
- Pages with `live=True` are re-fetched whole and `#main` is swapped in place
  (`dash/live.js`). A server-rendered section therefore refreshes for free.
- The packet page is `/p/{project}/{wpid}`: the `packet` view and
  `packet.html`. The VS Code form is at about lines 69-78.
- The Overview is the `overview` view, built by `data.overview` and rendered by
  `overview.html`.
- **Gating:**
  - `Guard` makes non-owners on the network listener read-only, but they can
    still GET every page.
  - The owner-only rule therefore has to be enforced inside the handler. A
    helper does not exist yet.
  - The owner is `authz.home_owner(home)` or `gate.owner`.
- **Background:** the `wpk-watch` thread (`dash/runner.py:_watch_loop`) runs
  every 60 s in the lease-holding board. There is one per home.

## 2. Design

### 2.1 Identity: launch, open and session

- **Launch** is one editor server process lifetime: a local `serve-web` pid,
  or one IDE job. Each launch gets a random `launch_id`
  (`L-<12 hex>`), which is written to `ide/servers/<key>/launch` and appended to
  `ide/servers/<key>/launches.jsonl`:
  `{launch_id, key, target, backend: local|job, started, ended, pid?, job_ref?, host?}`.
  - When a job's `ref` and `host` become known, the job fields are updated:
    the dispatcher sets `ref`, and `ide_job` writes `host`. That way history
    survives the `JobRecord` removal.
- **Open** is one "Open in VS Code" click.
  - `register(path, size, *, project, wpid, by)` appends
    `{t, project, wpid, by, launch_id}` to `ide/servers/<key>/opens.jsonl`.
    The `launch_id` is filled in once the launch exists.
  - This records reopen-from-another-packet and new-job-after-old-ended events.
- **Env carried into the editor:** every process the editor spawns inherits it,
  and that includes the extension host, extensions that start `claude` or
  `codex`, and integrated terminals.
  - The env is `WPK_IDE_LAUNCH=<launch_id>` and `WPK_IDE_KEY=<key>`, and
    **nothing about the packet** (changed in S1). Any packet in a server env
    goes stale as soon as a second packet opens the same target. The binder
    therefore decides the packet at bind time, from `opens.jsonl`
    (`ide_launch.packet_of`) or from a terminal's workspace `WPK_WPID`.
  - Local backend: set it through `Popen(env=...)`.
  - Job backend: the launch id travels in the job's argv
    (`ide_job <dir> --launch L-… -- …`). `ide_job` sets the env for the server
    child. This replaced `Task.env`, which the LSF and Slurm backends never
    forward, so the change is backend-agnostic. This keeps the change small next to
    the downstream `u20-ide-mtls.patch`. Touch only the env and add a collector
    thread; do not touch the transport.
  - S0 confirms that the extension host inherits the server env with both
    serve-web and openvscode-server.
- **Folder targets:** ~~write per-key machine settings~~ **dropped (S0).**
  `--server-data-dir` (`ide/data`) is shared by every server, so machine
  settings are not per key. Folder targets rely on the server env alone. In a
  shared packet-layout folder, the packet stays empty unless the key has a
  single open.

### 2.2 Binding a harness session to a launch (attribution)

The collector runs on the execution host (§2.4). Each pass:

1. **Process scan.** Walk descendants of the editor server pid: the local
   `serve.pid`, or the child that `ide_job` spawned.
   - For each `claude` or `codex` process, read `/proc/<pid>/environ` and keep
     **only** the `WPK_IDE_LAUNCH`, `WPK_PROJECT` and `WPK_WPID` values. Discard
     the rest in memory and never log it.
   - A process qualifies only when its `WPK_IDE_LAUNCH` equals this launch's id.
     That excludes descendants that happen to inherit a stale env.
2. **Session id.**
   - **Claude:** read `~/.claude/sessions/<pid>.json` (check that `procStart`
     matches `/proc/<pid>/stat`) to get `sessionId`, `entrypoint`, `status` and
     `cwd`. Locate the transcript as
     `~/.claude/projects/<escaped cwd>/<sessionId>.jsonl`.
   - **Codex:** take the open `rollout-*.jsonl` from `/proc/<pid>/fd`. S0
     verifies that Codex keeps it open. If it does not, use the newest rollout
     whose `session_meta.cwd` matches and whose timestamp is ≥ the process start,
     and label the result `workspace`.
   - Honour `CLAUDE_CONFIG_DIR` and `CODEX_HOME` when they are in the process's
     WPK-filtered view of the env. Read those two keys as well.
3. **Attribution level**, stored per session:
   - `confirmed`: process env carries this `launch_id`, and the session id came
     from the pid map or an open fd.
   - `workspace`: there is no process link, for example because the session
     ended between scans or ran while no collector was alive.
     - Both of these must hold: the transcript's VS Code client marker (Claude
       `entrypoint` = the extension's value; Codex `session_meta.source ==
       "vscode"`), **and** a `cwd` under the target folder within the launch
       window.
     - It is shown as "workspace match". A transcript with only a cwd match and
       no client marker is **omitted**. That rule covers unrelated CLI sessions in
       the same directory.
   - **Never attributed:**
     - any session id that a scheduled step recorded (`steps/*/meta.json`
       `session_id` for runs under the target, through `layout.runs_dir`, which
       covers both layouts)
     - `entrypoint` = `sdk-cli`
     - Codex `source = exec`
4. **Packet and job fields:**
   - Packet: use `WPK_WPID` from the process env (a terminal in a per-packet
     workspace), else the single open for the launch. Leave it empty when it is
     ambiguous.
   - Job: `job_ref` and `host` come from the launch record, and only for
     `confirmed`.

Bindings are keyed by `(harness, session_id)` and are sticky. A resumed session,
whether the same id appears in a new process or after a restart, keeps its
binding and counts. A new launch_id is added to the session's `launches` list.

### 2.3 Normalizing events and usage (S2)

Both normalizers are pure, incremental readers: `feed(state, lines) -> state`.
`state` is small and serializable. Each emits:
`{model, last_event, last_event_t, last_activity_t, usage{input, cache_read,
cache_write, output, thinking, total}, usage_reported: bool, turn_state}`.

**Claude JSONL**
- **Identity:** `sessionId`, `entrypoint`, `cwd`, `timestamp`.
- **Model:** the latest assistant `message.model`, skipping `<synthetic>`.
- **Usage:** keep `pending = {message.id: usage}` for the most recent id, and
  replace (never add) on each revision. When a new id appears, fold the previous
  one into the running totals. Each logical message is counted once, and state
  stays O(1).
- **Last event:** taken from the newest content block **type and tool name
  only**:
  - `Read`, `Grep`, `Glob`, `LS` give "Read requested".
  - `Bash` gives "Shell command requested".
  - `Edit`, `Write`, `MultiEdit`, `NotebookEdit` give "Edit requested".
  - `WebFetch`, `WebSearch` give "Web request".
  - `Task` and `Agent` give "Sub-agent requested".
  - `AskUserQuestion` and `ExitPlanMode` give "Asked for input".
  - Any other name, including MCP names (`mcp__…` would leak server names), gives
    "Tool requested".
  - A user record (no content kept) gives "Prompt submitted".
  - An assistant message with `stop_reason == "end_turn"` gives "Turn finished".
- **Waiting or busy:** only from `sessions/<pid>.json` `status` while the
  process is live. Otherwise it is unknown.

**Codex rollout**
- **Identity:** `session_meta.payload.{id|session_id, cwd, source, originator}`.
  `source` decides the client kind, even when `originator` is `codex-tui`.
- **Model:** the latest `turn_context.payload.model`.
- **Progress:**
  - `task_started` or `turn_started` gives "Turn started".
  - `task_complete` or `turn_complete` gives "Turn finished".
  - `user_message` gives "Prompt submitted".
  - `function_call` with name `shell` or `exec_command` gives "Shell command
    requested". `apply_patch` gives "Edit requested". Any other name gives "Tool
    requested".
  - `exec_approval_request`, `apply_patch_approval_request` or
    `request_user_input` give "Asked for input". Exact names are confirmed in S0.
- **Usage:** both sources are cumulative snapshots, so take the latest and
  **never sum** them.
  - Prefer `token_usage_record.payload.thread_token_usage`.
  - Otherwise use `event_msg/token_count.info.total_token_usage`. A `null` info
    is skipped.
  - Once a `thread_token_usage` has been seen in a session, ignore
    `token_count`.
  - Map `cached_input_tokens` to `cache_read` and subtract it from input, and map
    `reasoning_output_tokens` to `thinking`, as `harness/codex.py` already does.
    Factor that mapping into a shared helper.
- **No usage seen:** `usage_reported=false`, and the view shows "unreported".
  Likewise, a missing model shows "unreported".

**Robustness**
- Each file has a cursor `{dev, ino, size, offset, partial_tail_hash}`.
  - A smaller size or a new inode means rotation or truncation: reset and
    re-read from 0, with a bounded read.
  - A partial final line is left for the next pass.
  - Malformed lines are skipped and counted.
- Each pass reads at most N bytes per file (default 4 MiB), so a huge backlog is
  caught up over several passes.

### 2.4 Hosting the collector (S4)

- **Module:** `work_packet/ide_sessions.py`, with `collect(launch, home, now)`
  for one pass, the normalizers and the store. It is stdlib-only, so `ide_job`
  can import it cheaply.
- **Local backend:**
  - A board thread, `wpk-ide-sessions`, runs a pass every 5 s for each live
    local launch and every 60 s for the workspace-fallback sweep.
  - The thread is started next to `wpk-watch` in the lease-holding board, and it
    runs only when `[ide] sessions = true` (default true) and at least one
    launch is live.
- **Job backend:** a monitor runs on the exec host in parallel with the editor,
  as a daemon thread in `ide_job.main`. It runs `collect` for its own launch
  every 5 s, and it sends records through a **sink**.
- **Sinks:** the collector produces allowlisted records and hands them to a
  sink. It does not know where they go.
  - `FileSink` (default): writes into `$WPK_HOME/ide/sessions/`. This adds no new
    requirement. The job backend already depends on a shared `$WPK_HOME`:
    `ide_job` writes `endpoint`, and the board reads the token, both under
    `ide/servers/<key>/`.
    - Records survive while wpkd is down, so a board restart loses nothing.
  - `PushSink` (S4b, optional): the monitor POSTs records back to wpkd.
    - It uses wpkd's **existing** listener, `POST /ide/sessions/push`, so no
      new listener is opened. The address comes from `server.json`, or from
      `WPK_BOARD_URL` passed through `Task.env`.
    - Each launch gets its own bearer token, `WPK_IDE_PUSH_TOKEN`, carried in
      `Task.env`. The token is stored hashed with the launch record. It may only
      write sessions for that launch_id, and it is revoked when the launch
      ends.
    - The board re-validates every record against the same allowlist
      (`store.write`) before persisting it.
    - When wpkd is unreachable, the monitor keeps the latest record per
      session in memory (a bounded queue) and resends it. Records are
      idempotent because usage is cumulative and the latest record wins.
    - Use this when the downstream transport (`u20-ide-mtls.patch`) means the
      exec host does not share `$WPK_HOME`. It needs exec host → board
      reachability, which the reverse proxy path does not guarantee.
      **Confirm with downstream** whether the farm's exec hosts share the home
      and can reach wpkd.
    - Selected by `[ide] sessions_sink = "file" | "push" | "auto"`. With `auto`,
      the monitor uses push when `WPK_IDE_PUSH_TOKEN` is set and the home is not
      writable.
  - The local backend always uses `FileSink`.
- **Never in the request path:** page handlers only read the store.

### 2.5 Store, privacy and retention

- **Location:** `$WPK_HOME/ide/sessions/<harness>-<session_id>.json`. These
  files are owner-only (dir 0700, files 0600) and are written atomically
  (tmp + rename).
  - Each file has one writer at a time: the collector for that launch. When two
    launches meet the same resumed session, it is last-writer-wins on monotonic
    `last_activity_t` and usage `total`.
- **Allowlist writer:** `store.write(rec)` builds the JSON from a fixed schema
  and drops unknown keys.
  - **The record:** `harness`, `session_id`, `attribution`, `project`, `wpid`,
    `launch_ids`, `key`, `job_ref`, `host`, `client` (`vscode-ext`, `terminal`
    or `unknown`), `model`, `last_event` (enum), `last_event_t`,
    `last_activity_t`, `turn_state`, `usage{…}`, `usage_reported`, `cursor{…}`,
    `seen_since`.
  - String fields are validated by pattern (ids, hostnames, model names), and
    `last_event` must be a member of the enum.
- **Never stored or rendered:** prompts, replies, tool arguments and output, env
  values other than the three WPK keys, transcript paths outside the cursor,
  and raw lines.
- **Retention:** drop sessions with `last_activity_t` older than `[ide]
  sessions_keep_days` (default 30), and keep at most 500 records. Pruning
  happens in the board thread.
- **Separate from the step ledger:** nothing under `runs/…/steps/` is created,
  and `budget.ledger`, `stats` and `history` never read this store. A
  test asserts this.
- **No dependencies:** monitoring needs no budget provider, model call or extra
  listener.

### 2.6 UI (S5)

- **Owner gate:** add `dash/app.py:is_owner(request)`. It is true for loopback
  and unix listeners as the local user. On network and tailnet listeners it is
  true only when `state.user == gate.owner` / `authz.home_owner`.
  - The view-model helper returns `None` for non-owners, so the template omits
    the section entirely.
  - No new JSON route is needed, because live refresh re-renders the page. If
    one is added later, it must call `is_owner` and return 404 otherwise.
- **Packet page** (`packet.html`, after the Open in VS Code form): an
  `<h2 id="vscode-sessions">VS Code sessions</h2>` table.
  - Columns: Harness, Session (short id, 8 chars), Model, Last event (with
    relative time), Last activity, Tokens (total; title = breakdown, or
    "unreported"), Attribution (a "workspace match" badge when not confirmed),
    Job/Host (only when confirmed and job-backed).
  - Rows are sorted by `last_activity_t` descending, and there is one row per
    session.
  - Rows for this packet show first. The rows for the same key with an empty
    wpid follow under "Shared editor (packet not determined)".
- **Overview:** a "Recent VS Code sessions" section after "Running now". It
  shows the 8 most recent sessions across packets, each linked to
  `/p/{project}/{wpid}#vscode-sessions`, or to `/p/{project}` when the wpid is
  empty. It is hidden when the list is empty or the viewer is not the owner.
- **Reads:** `ide_sessions.view(home, project=, wpid=)` reads the store dir
  through an mtime-validated in-process cache, so no transcript is opened at
  request time.

### 2.7 Config

```toml
[ide]
sessions = true            # collector + panel
sessions_keep_days = 30
sessions_poll_s = 5
```

## 3. Implementation steps

### S0 Spike (no product code)
- [x] (user confirmed; extension.js also copies `process.env`) Launch `code serve-web` with `WPK_IDE_LAUNCH=x`. Confirm the variable
      reaches the extension host and integrated terminals, and the
      `claude` and `codex` processes started by their extensions. Check
      openvscode-server too, if it is used anywhere.
- [x] Claude extension: record its `entrypoint` value and its process tree.
      Confirm that `sessions/<pid>.json` is written for extension-spawned
      processes, and check `procStart` semantics.
- [ ] **(remote Q1–Q4)** Codex extension and TUI in a terminal: confirm that `session_meta.source`
      is `vscode` or `cli`, whether the rollout stays open (`/proc/<pid>/fd`),
      the approval and input event names, and `token_usage_record` versus
      `token_count`.
- [~] Claude: same id, same file. Codex: remote Q5. Claude `--resume` and Codex resume: is it the same session id, and the
      same file or a new one?
- [x] Is the user-data-dir machine settings file per key? (No; it is shared.) It decides the
      §2.1 folder-target env.
- [ ] (moved to S2: synthetic fixtures built from the observed shapes) Capture short, **sanitized** fixtures into `tests/data/ide_sessions/`.
      Replace all text with `SENTINEL-*` markers so the privacy tests can use
      them.
- Record the findings in this file under "Spike results" and adjust §2 if
  anything differs.

### S1 Launch identity
S1 notes (2026-11-04):
- **New module:** `src/work_packet/ide_launch.py`, stdlib only. It provides
  `start`, `update`, `current`, `history`, `find`, `record_open`, `opens`,
  `packet_of` and `env`. Files are 0600.
- **Where launches are recorded:**
  - `dash/ide.py`: `Backend._start` starts a launch and records the pid, and
    `_stop_now` sets `ended`. `JobBackend._start` starts a launch and passes it
    in the request and argv. `register(..., project, wpid, by)` records the
    open.
  - `sched/ide.py`: `request(..., launch=)`.
  - `sched/dispatcher.py`: on submit it adds `job_ref`, `job_id` and `batch` to
    the launch, and on finish it sets `ended` (helpers `_launch` and
    `_launch_ended`).
  - `sched/ide_job.py`: `--launch` sets the env and records `host` and `pid`.
  - `dash/app.py:ide_open` passes the board project name, `op.wpid` and
    `who(request)`.
- **Tests:**
  - New `tests/test_ide_launch.py` (5 tests) and
    `test_sched_ide.py::test_a_job_server_gets_its_launch_and_the_launch_keeps_the_job`.
  - `tests/fake_ide.py` now appends its `WPK_IDE_*` env to `<pids>.env`.
- **Regression run:** `test_ide*`, `test_sched*` and `test_dash` gave 180
  passed and 12 failed.
  - All 12 failures are in `test_sched_batch.py` (steps on a fake farm). They
    also fail with HEAD's `dispatcher.py`, so they predate this work. Most
    likely the cause is uncommitted changes elsewhere in the tree.

- [x] `dash/ide.py`:
  - `register(path, size=None, *, project=None, wpid=None, by=None)` appends to
    `opens.jsonl`.
  - Add `launch_env(key)` and a `launches.jsonl` writer.
  - `Backend._start` creates the launch and passes `env=` to `Popen`. `_adopt`
    reuses the existing `launch` file.
- [x] `dash/app.py:ide_open` passes `op.project`, `op.wpid` and `who(request)`.
- [x] `sched/dispatcher.py:_ides` (records the ref; env goes through argv, not `Task.env`):
  - sets `Task.env` from `launch_env`
  - records `job_ref` on the launch on submit
  - sets `ended` on finish
- [x] `sched/ide_job.py` records `host` on the launch and exports the env to the
      server child.
- [x] ~~Folder-target terminal env~~: dropped in S0.
- [x] Tests: `test_ide_launch.py` (new) and `test_sched_ide.py`, extended (§4.1).

### S2 Normalizers
S2 notes (2026-11-04):
- **Readers:** `src/work_packet/ide_sessions.py` has `claude_feed`,
  `codex_feed`, `new_state`, `read_new` (cursor: dev, ino, offset and the
  overlong-line skip) and `scan`.
  - Event names are module constants. `turn_state` is one of waiting,
    working, finished or interrupted.
  - Usage is kept in Claude's key names.
  - The Claude reader reads only `user` and `assistant` records. It keeps the
    last 64 message ids open for revision and folds older ones.
  - The Codex reader takes the latest cumulative snapshot, and
    `thread_token_usage` wins over `token_count`.
- **Shared mapping:** `harness/codex.py` gained `claude_names()`, the
  OpenAI → Claude usage mapping, which `parse` now uses too.
- **Fixtures:** `tests/data/ide_sessions/{claude,codex}_vscode.jsonl` are
  synthetic, follow the S0 shapes, and are full of `SENTINEL-*` text.
- **Tests:** `tests/test_ide_sessions.py` has 12 tests. Run together with
  `test_harness.py`, that is 36 passed.

- [x] `ide_sessions.py`: `ClaudeReader`, `CodexReader`, the cursor and rotation
      handling, the `LastEvent` enum and the usage fold. Share the Codex usage
      mapping with `harness/codex.py`.
- [x] Unit tests on the fixtures and on synthetic edge cases (§4.2).

### S3 Binder and store
S3/S4 notes (2026-11-04):
- **Collector** (`ide_sessions.py` below `# -- S3`):
  - `descendants`, `proc_env` (keeps only `ENV_KEEP`), `open_rollouts`,
    `claude_pid_session` (checks `procStart`), `claude_transcript`,
    `live_sessions`.
  - `Collector(home, launch, root, env).pass_once()`:
    - Confirmed sessions are found through live processes.
    - The workspace sweep runs every 60 s and needs a vscode marker, a cwd
      inside `target_folders`, and activity within the launch window.
    - Bound sessions whose process has gone get a last read.
    - Scheduled steps' session ids are excluded (`step_sessions`).
  - Packet: from `ide_launch.packet_of` over this launch's opens, overridden
    by a terminal's `WPK_WPID` only when exactly one open has that wpid.
- **Store:**
  - `write` and `clean` apply the `FIELDS` allowlist on write and again on
    read. `records`, `read`, `prune`.
  - `<harness>-<sid>.json` holds the record and `.cur` holds the per-file
    reader state, both 0600.
  - Attribution goes workspace → confirmed and never back.
  - A session spread over several files (Codex resume default) has its usage
    summed over the files.
- **Hosting:**
  - `local_pass(home, collectors)` covers local launches; the board's
    `Runner._sessions_loop` thread (`wpk-ide-sessions`) calls it.
    - It runs only with `[ide] web` and `[ide] sessions`, every
      `sessions_poll_s`.
    - It prunes hourly by `sessions_keep_days`.
  - Job launches: `JobBackend.job_argv` adds `--collect <poll_s>`.
    `ide_job.collect` runs a daemon thread on the exec host, writing into the
    shared home (`FileSink` in §2.4 terms; no sink abstraction yet, added
    with S4b if needed).
- **Config:** `[ide] sessions`, `sessions_poll_s` and `sessions_keep_days`
  were added to `schema.IDE_DEFAULTS`, with validation.
- **Tests:** `tests/fake_harness.py` provides the editor-server, Claude and
  Codex stand-ins. `tests/test_ide_sessions_bind.py` has 16 tests covering
  §4.3 and §4.4.
  - The new tests (33) passed 3 runs in a row.
  - Regression (`test_ide*`, `test_sched_ide`, `test_dash`, `test_schema*`,
    `test_harness`, `test_runner*`, `test_config*`): 206 passed.
- **Not covered yet:**
  - the fakebatch LSF path (the argv is the same; covered by the local
    scheduler)
  - "a request handler never opens a transcript" (that is S5: the view reads
    only the store)

- [x] Process scan (descendants of a pid, WPK-filtered environ), the Claude pid
      map, the Codex fd lookup, and the attribution rules. Build the
      step-session exclusion set through `layout.runs_dir`.
- [x] `store.write` and `read` with the allowlist, atomic writes, perms and
      retention.
- [x] Tests (§4.3).

### S4 Hosting
- [x] A `wpk-ide-sessions` thread in `dash/runner.py`, gated by config and lease.
- [x] A collector thread in `sched/ide_job.py`, which runs the monitor through
      the `Sink` interface. `FileSink` is the default.
- [x] Tests (§4.4).

### S4b Push channel (optional; needs the downstream answer on shared home)
- [ ] `PushSink`: bounded latest-per-session queue, retry with backoff, no
      blocking of the editor.
- [ ] Per-launch push token: generated at launch, stored hashed in the launch
      record, sent through `Task.env`, revoked on `ended`.
- [ ] `POST /ide/sessions/push` on wpkd's existing app:
  - Bearer token auth, exempt from the CSRF/Origin check in `Guard` for this
    route only.
  - Accepts records only for the token's launch_id, re-validates through
    `store.write`, and caps body size.
- [ ] `[ide] sessions_sink` config; `auto` selection.
- [ ] Presence records ride the same channel (`collaboration.md` §4.2, §12;
      added 2026-11-07 by `collaboration-plan.md` C7e, so it isn't retrofitted).
  - Where a session's host has no shared `$WPK_HOME`, the hook (`hookcmd`)
    can't write `<project>/presence/<source>.json`. It posts the record
    instead, as `{"kind": "presence", "project", "source", "record"}` to
    `POST /ide/sessions/push`, with the same token and size cap.
  - wpkd re-validates the record (`presence.beat`'s fields only) and writes it
    with `presence.beat`, so `presence.live` and the board read it as they read
    a local one. The record's `t` is wpkd's clock on arrival, not the remote
    host's.
  - Only sources under the token's launch are accepted: a launch can't speak
    for another project.
  - The queue keeps the latest record per source, and a presence record never
    holds up a session record.
  - Tests: a remote beat makes the card read "you · <host>". A record for
    another project is refused. A stale remote beat expires by the TTL.
- [ ] Tests (§4.4b) and docs (`docs/server.md` route list).

### S5 UI
S5 notes (2026-11-04):
- **Owner gate:** `Guard` now sets `scope["state"]["owner"]`. It is true on
  loopback, unix and tailnet, where the user is someone the Guard lets act,
  and on the network listener only for the board owner.
  `dash/app.py:is_owner(request)` reads it, and defaults to true without a
  Guard (tests).
  - No JSON route was added. Live refresh re-renders the page.
- **Views** (`ide_sessions.py` below `# -- S5`): `cached_records`, keyed by
  the store directory's mtime, `row`, `packet_view` (mine and shared) and
  `recent_view` (8 newest).
- **Templates:**
  - `templates/_vscode.html` (`vsm.table`).
  - `packet.html` shows `#vscode-sessions` after the Open in VS Code form,
    with "Shared editor (packet not determined)" rows.
  - `overview.html` shows "Recent VS Code sessions" after Running now /
    Coming up.
- **Tests:** `tests/test_ide_sessions_dash.py` has 6 tests. The regression
  over IDE, dash, server, login, schema, harness and studio/sched dash was 317
  passed.

- [x] `is_owner`, `ide_sessions.view`, the section in `packet.html` and the
      Overview section in `overview.html`, wired through the `packet` and
      `overview` views using `run_in_threadpool`.
- [x] Tests (§4.5).

### S6 Docs
See §5.

### S7 Acceptance
See §4.6 and §6.

## 4. Test plan

The fake processes are small Python scripts named `claude` and `codex` (as
`argv[0]` via a symlink). They inherit env and write fixture-shaped
`sessions/<pid>.json`, transcripts and rollouts under a tmp
`CLAUDE_CONFIG_DIR` and `CODEX_HOME`. The fake editor is `tests/fake_ide.py`,
extended with a `--spawn <script>` option so that children inherit the server
env.

### 4.1 Launch identity (S1)
- `register` with project and wpid writes `opens.jsonl`. Opening the same
  target from two packets gives one key and two opens, and the launch env drops
  `WPK_WPID`.
- Local backend: a spawned child sees `WPK_IDE_LAUNCH`. After a board restart
  (`_adopt`), the launch_id is unchanged. After an idle stop and reopen, there is
  a new launch_id.
- Job backend (`test_sched_ide.py`, local scheduler):
  - `Task.env` carries the launch env.
  - The launch record gets the `job_ref` and the `host`.
  - After the job ends and the target is reopened, there is a new launch with a
    new ref.
  - `launches.jsonl` keeps both.
- `tests/fakebatch` LSF: `bsub` receives the env, and the ref is recorded.

### 4.2 Normalizers (S2)
- **Claude:**
  - Repeated assistant records with the same `message.id` and growing usage are
    counted once, using the final values.
  - Interleaved ids are handled.
  - The tool-name mapping works, and an MCP tool gives "Tool requested".
  - `end_turn` gives "Turn finished".
  - With no usage at all, the result is `usage_reported=false`.
- **Codex:**
  - `source=vscode` with `originator=codex-tui` is classified as vscode.
  - The model comes from `turn_context`.
  - `token_count` with `info: null` is ignored.
  - Cumulative snapshots are not summed.
  - When `thread_token_usage` and `token_count` both exist for one response, the
    total equals `thread_token_usage` and is not doubled.
- **Robustness:**
  - A truncated last line is picked up on the next pass.
  - Truncation and rotation (new inode, or smaller size) cause a reset.
  - Garbage lines are skipped.
  - A 50 MB file is caught up within the per-pass byte bound.

### 4.3 Attribution and store (S3)
These are the scenarios required by the request:
- **Two packets sharing a checkout:** a session started in a terminal whose
  env has `WPK_WPID=A` goes to A. A session from the extension (server env,
  wpid ambiguous) is shown with an empty packet and the project set.
- **Two sessions in one editor:** two rows, with separate counts.
- **An unrelated CLI session in the same directory:** not a descendant and
  `entrypoint=cli`, so it is **omitted**. Variant: an extension-marked
  transcript with no process link gives `workspace`.
- **A scheduled step in the same folder:** its session id is in a step's
  `meta.json`, so it is omitted even with a cwd match.
- **Resumed after restart:**
  - Kill the collector, append more events, and resume the same session id in a
    new process.
  - The record keeps its identity, the totals continue without
    double-counting, and `launch_ids` grows.
- **Pid reuse:** a `sessions/<pid>.json` whose `procStart` does not match is
  ignored.
- **Privacy (sentinel):**
  - Fixtures contain `SENTINEL-PROMPT`, `SENTINEL-ARG`, `SENTINEL-OUT`,
    `SENTINEL-REPLY` and an env var `SECRET_TOKEN=SENTINEL-ENV`.
  - After collecting, grep the whole `ide/sessions/` tree, `launches.jsonl`,
    `opens.jsonl`, logs, and the rendered packet and Overview HTML. No
    `SENTINEL` may appear.
- **Allowlist:** `store.write` with extra keys or bad patterns drops or rejects
  them.
- **Ledger separation:** `budget.ledger`, `stats.collect` and `/stats` output
  are unchanged after sessions are collected.
- **Retention:** old records are pruned and the record cap is enforced.

### 4.4 Hosting (S4)
- **Local:**
  - The board thread picks up a new session within one poll.
  - The thread does not start when `[ide] sessions = false`.
  - A request handler never opens a transcript. Check this by patching `open`
    on the transcript path during a GET.
- **Job:** the `ide_job` collector thread writes the store from the exec-side
  process (local scheduler and fakebatch). It survives a board restart, and the
  record still shows the same `job_ref` and `host` while the job lives.

### 4.4b Push channel (S4b)
- **Round-trip:** the monitor with `PushSink` against a `TestClient` wpkd.
  The record lands in the store and the page shows it.
- **Rejected requests:**
  - a wrong token, or a token from another launch
  - a revoked token, after the launch ended
  - a record carrying extra keys or `SENTINEL` text (dropped by the
    allowlist)
  - an oversize body
- **wpkd down:** records queue, only the latest per session is kept, and they are
  delivered after wpkd comes back. Totals are not doubled.
- **No new listener:** the set of listening sockets before and after is
  unchanged.

### 4.5 UI and auth (S5)
- **Packet page:**
  - The section lists rows newest first, and two sessions give two rows.
  - Missing model or usage shows "unreported".
  - A workspace-match row carries its badge, and a confirmed job row shows the
    job and host.
  - An ambiguous row appears under "Shared editor".
- **Live update:** append events, re-GET, and see the row's last event, model and
  tokens change. This is the same path as `live.js`.
- **Overview:** shows recent sessions linking to the packet, and is hidden when
  there are none.
- **Owner gate:** using the `test_server.py` Guard + fake Tailnet and the
  network-listener setup, another signed-in user GETs the packet page and the
  Overview.
  - The section is absent and no `SENTINEL` or session id appears.
  - Any data route returns 404 or 403.

### 4.6 Live checks (`WPK_LIVE=1`, marker `live`)
- `tests/test_ide_sessions_live.py` uses the real `claude` (haiku: this is
  plumbing) and `codex` CLIs. Each is started as a child of the fake editor with
  the launch env, runs one trivial turn, and checks that the row shows the model,
  "Turn finished" and non-zero tokens with `confirmed`.
- Manual matrix with real Web VS Code (§6): run both harnesses as an extension
  and in a terminal, on the local and the job backend.

## 5. Doc plan

S6 notes (2026-11-04), what was written:
- `docs/vscode-plan.md`:
  - a new **§4.5** user reference covering where to look, the columns, the
    events, attribution, what is kept, and the limits
  - the config keys in §6
  - a pointer in Open questions
  - a status-log entry
  - The design and plan stay in this file. The "§8" proposed below became
    §4.5, next to the other web VS Code sections.
- `docs/overview.md`: §5a Recent VS Code sessions.
- `docs/ide.md` §1: a pointer.
- `docs/server.md` §2.1: `request.state.owner` and the owner-only views.
- `docs/packet-page.md` §6: the project page's VS Code sessions.
  - S5 addition: sessions are also shown on the tabbed project page
    (`/p/<project>`, Overview tab, all of the project's sessions with a
    packet column). The packet-page doc calls that page *the* packet page.
- Not done:
  - `docs/setup.md`: the IDE config lives in vscode-plan §6, so it was
    put there instead.
  - `docs/vscode-monitor-results.md`: written at handback (S7).

S7 notes (2026-11-04):
- **Live check:** `tests/test_ide_sessions_live.py` (`WPK_LIVE=1 -m live`).
  - Claude passed with a real haiku turn.
  - Codex was skipped (not logged in here).
- **Full suite**, minus `test_sched_batch.py` (pre-existing failures): 1080
  passed, 23 skipped.
  - `test_packet_layout.py::test_dash_pages_match_the_legacy_layout` flakes
    on step durations (0.0s/0.1s) in both directions. It predates this work.
- **Handback:** `docs/vscode-monitor-results.md`.
- **Remaining:** the remote-agent questions, the Codex live check, the farm
  smoke test, and S4b if needed.

- `docs/vscode-plan.md`: add **§8 Session monitoring** covering the launch
  identity and env, the collector and the attribution levels. Move this out of
  "Later", and add the V6 build row and a status log entry.
- `docs/ide.md` §1/§4.3: one paragraph with a pointer to vscode-plan §8.
- `docs/overview.md`: document the "Recent VS Code sessions" section.
- `docs/packet-page.md`, or a short note covering `packet.html`, since the doc
  describes the tabbed page: the VS Code sessions section, its columns, the
  meaning of "unreported", "workspace match" and "Shared editor", and the
  meaning of each last-event value. Include the point that idle editor ≠ closed
  tab ≠ turn finished.
- `docs/server.md` §2.1: the owner-only panel rule (`is_owner`), and any new
  route.
- `docs/setup.md` (config section): the `[ide] sessions*` keys and the
  requirement that `$WPK_HOME` is shared with exec hosts for job-backed editors.
- `docs/vscode-monitor-results.md` (new, at handback): the attribution matrix
  and test results (§6).

## 6. Acceptance and handback

**Manual matrix.** Fill this in during S7 and record each cell as
*confirmed*, *workspace match* or *not attributed*.

| Harness / launch | Local editor | LSF-hosted editor |
|---|---|---|
| Claude, VS Code extension | | |
| Claude, integrated terminal | | |
| Codex, VS Code extension | | |
| Codex, integrated terminal | | |

Expected: all *confirmed* through the process link. A session that ends between
polls with no collector alive falls to *workspace match* for extensions, and to
*not attributed* for terminal CLI sessions, because they carry no client marker.

**Downstream smoke checklist** (on the farm, with the AMD patch):
1. Open a packet in an LSF-hosted editor and start a Claude session in the
   extension.
2. With the board open, see the row appear with the job ID and host.
3. Run a turn and see the last event, model and tokens update.
4. Restart the board and check that the same session row is still associated
   with the same live job, and that the counts have not reset.
5. Repeat with Codex in a terminal.

**Handback contents:** the upstream commit or patch, plus the dashboard
navigation (packet page → VS Code sessions, Overview → Recent VS Code sessions).
Also include:
- the config keys
- the shared-`$WPK_HOME` requirement
- the test results (pytest summary and the live run)
- the filled matrix above

Commits and pushes are done by the user.

## 7. Risks and open questions

- The extension host may not inherit the server env with some server builds.
  S0 decides this. The fallback is a client marker plus `workspace` only for
  extensions.
- `~/.claude/sessions/<pid>.json` is an undocumented, internal Claude file.
  Pin the tested versions, and degrade to `workspace` when it is absent.
- Reading `/proc/<pid>/environ` is Linux-only and same-uid only. On macOS the
  local backend gets `workspace` attribution only.
- With a non-shared `$WPK_HOME`, `PushSink` (§2.4) is the channel. It needs
  exec host → wpkd reachability. Open question for downstream: does the AMD
  mTLS transport also replace the shared `endpoint`/`token` files? If it does,
  push becomes the default there.

## Spike results

Done 2026-11-04 on this machine. Versions: Claude Code 2.1.280 (CLI) with the
Claude VS Code extension 2.1.318 installed in `ide/data/extensions`, and
codex-cli 0.147.0 (not logged in here, so no Codex turn completed). Scratch
logs are in the session scratchpad and are not needed again.

**Claude: confirmed**
- **The extension's process env:**
  - `extension.js` builds the child env as `{...process.env}`, then adds
    the user's `claudeCode.environmentVariables` and sets
    `CLAUDE_CODE_ENTRYPOINT="claude-vscode"`.
  - **`WPK_IDE_LAUNCH` therefore reaches the extension's `claude` process.**
  - It may also set `CLAUDE_CONFIG_DIR` (through `claudeProcessWrapper` or user
    env). The collector must read it from `/proc/<pid>/environ`.
- **Binary path varies:** the extension runs
  `resources/native-binary/claude`, and the CLI runs `.../claude-code/bin/claude.exe`.
  → Detect Claude processes by the existence of `sessions/<pid>.json`, not by
  name.
- **Pid map in stream-json mode:** a `claude -p --input-format stream-json`
  process (which is how the extension runs Claude) writes
  `~/.claude/sessions/<pid>.json` with `sessionId`, `entrypoint: "claude-vscode"`,
  `kind: "interactive"`, `status: idle|busy`, `cwd` and `procStart`.
  - `procStart` is `/proc/<pid>/stat` field 22 (starttime in clock ticks), so
    it works as the pid-reuse guard.
  - **The file is deleted when the process exits.** The binding must be
    captured while the process is live (the 5 s poll). Shorter sessions fall
    back to `workspace` through the transcript marker.
- **Transcript contents:**
  - Every `user`, `assistant` and `attachment` record carries
    `entrypoint: "claude-vscode"`, which is the client marker for the
    workspace fallback.
  - The same `message.id` appeared twice with usage, so dedupe by id is
    required.
  - `stop_reason: "end_turn"` is present.
  - The transcript also contains `last-prompt`, `ai-title`, `queue-operation`,
    `attachment`, `cost-state` and `atis-latch` records.
  - `last-prompt`, `ai-title` and `attachment` carry user text. **The reader
    must parse only `user` (type and timestamp only) and `assistant`
    (`message.id`, `model`, `usage`, `stop_reason`, content block types and
    tool names) and skip everything else.**
- **Resume:** `--resume <id>` keeps the same session id and **appends to the
  same file** (25 → 39 lines). Session identity across resume is therefore
  trivially stable.

**Codex: partly confirmed**
- **Rollout fd:** a running `codex` process holds its
  `rollout-*.jsonl` open, and `/proc/<pid>/fd` shows it. Its environ carried
  `WPK_IDE_LAUNCH`. This was `codex exec`, and the extension/TUI is still to be
  confirmed (remote Q2).
- **Local rollouts (20):** the observed `source` values are `cli` (originators
  `codex_cli_rs` 0.92 and `codex-tui` 0.147) and `exec` (`codex_exec`). None
  is `vscode`, and there is no `token_usage_record` here.
- **`token_count`:**
  - `payload.info` is often `null`.
  - When it is present, it has `total_token_usage` and `last_token_usage`, each
    with `{input_tokens, cached_input_tokens, output_tokens,
    reasoning_output_tokens, total_tokens}`, plus `model_context_window`.
  - Use `total_token_usage`, the latest one.
- **`turn_context`:** has `model`, `cwd`, `approval_policy` and `sandbox_policy`.
- **Function names seen:** `shell`, `exec_command`, `apply_patch`, `update_plan`,
  `web_search`, `read_mcp_resource`, `list_mcp_resources`, and an empty `''`.
- **Event names seen:** `task_started`, `task_complete`, `turn_aborted`,
  `user_message`, `agent_message`, `agent_reasoning`, `item_completed` and
  `thread_settings_applied`. No approval or input events were present locally.

**Editor**
- `--server-data-dir` is shared by all servers, so machine settings are not per
  key. The folder-target env idea is dropped (§2.1).

**Design adjustments**, folded into the relevant step:
- **S3:** find Claude processes by the pid map file and Codex processes by a
  `rollout-*.jsonl` fd. Ignore process names.
- **S2:** use a strict record-type allowlist in the Claude reader. Map Codex
  `turn_aborted` to "Turn interrupted". Map `update_plan` to "Planning". A
  `web_search` call gives "Web request".

## Questions for the remote agent

These are open items that need someone with the downstream checkout, the farm,
or a logged-in Codex VS Code extension. Each one says which step it unblocks.
The default in brackets is what I'll build if no answer arrives.

1. **Codex VS Code extension, identity** (S2/S3):
   - Start one session from the extension in Web VS Code.
   - What are `session_meta.payload.source` and `originator`?
   - What is the process tree under the extension host? For example, is it one
     long-lived `codex app-server` hosting several threads?
   - Does that process's `/proc/<pid>/environ` carry the extension host env?
   - [Default: `source == "vscode"` is the client marker, and one process may
     hold several rollout fds, so each fd maps to one session.]
2. **Codex rollout fd lifetime** (S3): in the extension and in the TUI, does the
   process keep the rollout open **between** turns, while idle? With several
   threads, are all of their rollouts open at once?
   [Default: scan every poll, and keep a binding once seen.]
3. **Codex usage records** (S2):
   - Which versions write `token_usage_record` with
     `payload.thread_token_usage`, and what are its keys?
   - Does one response produce both `token_usage_record` and
     `token_count.info.total_token_usage`?
   - Is `input_tokens` inclusive of `cached_input_tokens`?
   - Please provide a short, scrubbed sample of both.
   - [Default: prefer `thread_token_usage`, ignore `token_count` once it is
     seen, and treat input as inclusive of cached, as `harness/codex.py` does.]
4. **Codex approval and input events** (S2): what are the exact `event_msg`
   types when Codex asks for exec/patch approval or asks the user a question
   (extension and TUI)? Are there `turn_started` and `turn_complete` variants
   alongside `task_*`? [Default: match `*approval_request` and
   `request_user_input`, and map any of `task_complete` or `turn_complete` to
   "Turn finished".]
5. **Codex resume** (S3): does resuming a session keep the same id? Does it
   append to the old rollout or start a new file?
   [Default: key by id and merge across files.]
6. **Claude on the farm** (S3):
   - What Claude Code version runs on the farm, and what extension version?
   - Is `~/.claude/sessions/<pid>.json` written there?
   - Is `CLAUDE_CONFIG_DIR` overridden downstream (settings or
     `claudeProcessWrapper`)?
   - When a permission prompt is showing, what `status` value appears
     (anything beyond `idle`/`busy`)?
   - [Default: show only `idle`/`busy`. Treat any other value as unknown.]
7. **Shared home and transport** (S4/S4b):
   - Is `$WPK_HOME` on a filesystem shared between the board host and the LSF
     exec hosts?
   - Does `u20-ide-mtls.patch` still use the `endpoint` and token files under
     `ide/servers/<key>/`, or does it carry them another way?
   - Can exec hosts open a connection to wpkd's listener?
   - [Default: `FileSink` only, with S4b deferred.]
8. **Exec-host `/proc`** (S3): is `/proc` mounted with `hidepid` on the exec
   hosts? A job reads only same-uid processes, so this should be fine.
   [Default: assume readable.]
9. **Editor server on the farm** (S1): is it `code serve-web`, or
   openvscode-server / code-server? This matters for env inheritance by the
   extension host. [Default: serve-web. The user confirmed inheritance there.]
10. **Supported versions** (S2): which Claude Code and Codex version range
    should the readers be pinned and tested against?
    [Default: Claude ≥ 2.1.280, Codex ≥ 0.147.]
