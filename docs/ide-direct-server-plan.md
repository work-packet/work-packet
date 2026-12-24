# One VS Code per packet: the board runs the server, not `serve-web`

Replaces the release pin of `docs/ide-split-desk-plan.md`.

## The problem

On 2026-11-18, the desk for fw-hdl-sync (key `63954d16ce9a`) stopped opening from the
board with "Not found.". The sequence was:

1. The desk launched at 03:24. The board pinned it to `stable-69047191…`.
2. At 14:18, `code serve-web` downloaded 1.147.0 (`8a14f0cc`) on its own and started a
   second server for the same desk.
3. From then on, `serve-web` returned 404 for every `/ide/<key>/stable-69047191…/` path.
   The pinned server was still running, holding a live `claude` session (11.5 h old) in
   one of its terminals, but nothing could reach it.
4. Open tabs were refused with "version mismatch".

The only way back was to end the desk, which also kills the Claude session. That will
happen again with every VS Code release (roughly monthly, plus point releases).

The cause is `serve-web` itself. It is a launcher that multiplexes releases, and it
updates on its own whenever it likes. It has no flag to pin a release or turn updates
off (`code serve-web --help`). Every part of the split-desk plan works around that one
fact: the pin, stranded-server detection, the duplicate-session warning, and reaping by
launch. Today showed the workaround cannot hold.

A second, independent gap: the desk key is `sha256(target path)` (`dash/ide.py:82`).
One packet can therefore have several desks, one each for its workspace file, packet
folder, worktree, clone, and kickoff workspace. Each desk has its own server, terminals
and Claude sessions.

## What the user gets

- **One VS Code per packet.** Every way of opening a packet in web VS Code (the packet
  page, `wpk ide`, dispatch kickoff, workspace or folder, worktree) lands in the same
  server, at the same terminals and the same Claude sessions. Changing what is open
  changes only the folder or workspace in the URL, never the server.
- **The board always connects.** The board started the server, knows its socket, and
  is the only one that can change it. If the server has died, opening the desk shows
  "Starting VS Code…" and brings it back. A 404 from a server the board can't see does
  not happen any more.
- **Updates never cut a session off.** A desk keeps the release it started with until
  it stops. A new VS Code release is downloaded in the background, and the desk shows
  something like:

  > VS Code 1.147 is ready. It takes effect the next time this desk starts.
  > [Restart now]

  "Restart now" first lists what a restart ends ("2 terminals, 1 Claude session
  (running 11 h), last active 3 min ago") and asks for confirmation. Desks that stop on
  their own (idle) come back on the new release with no prompt.
- **Visible on the dashboard.** The desk card shows the release, how long it has run,
  the agents inside it, and whether an update is waiting. Each launch's release is
  already recorded in `launches.jsonl`, so the history can show "1.146 → 1.147 on
  Nov 18".

## Design

### 1. The desk key is the packet

- `key_for` takes the packet, not the target path: `sha256(project root + wpid)[:12]`,
  or the project root for root, clone or plain opens that have no packet.
- `ide.resolve()` still decides what to open, but only as the `?folder=` /
  `?workspace=` query of the redirect.
- The server's `--server-base-path` stays `/ide/<key>`. One `server-main` opens any
  folder or workspace through the URL, which is checked against the live server below.
- The kickoff workspace (`cli.py:385-410`) registers the packet's desk with the kickoff
  workspace as the target.
- The existing `opens.jsonl` and `packet_of()` simplify: a desk *is* a packet, so the
  "opens disagree" case goes away.

### 2. One server per desk, found in `/proc`

Changed while building it: the lock is not inherited by the server. VS Code's node
hands every non-CLOEXEC fd down to the terminals, so a `nohup` job in one would hold a
desk's lock forever.

- **What enforces it:** a desk's servers are found by scanning `/proc` for
  `server-main` with the desk's `WPK_IDE_KEY` (`ide_stranded.servers`). This works
  for servers wpkd started, for ones an earlier board left, and for ones `serve-web`
  started, wherever they listen (the scan reads `--socket-path`).
- **Before starting** (`Backend._start_one`, under `servers/<key>/start.lock`, held
  only while starting):
  - **A server answers:** take it over (`_find`/`_take`). That is the one with agents
    in it, else the newest. The board proxies straight to its socket, past
    `serve-web`.
  - **One runs but none answers:** `IdeStuck`. The page says so, with **End it and
    start VS Code again** (`POST <base>/__wpk/restart`). A second server is never
    started beside it.
  - **None runs:** start one.
- **Fallback:** openvscode-server and the tests' fake server are not scanned. They
  are taken over by `serve.pid` as before. An old `serve-web` launcher with no server
  under it is ended rather than taken over.
- **Job backends:** one job per key, as before (`sched/ide.request`). Job keys are
  packet keys now too.

### 3. The board owns the VS Code releases

- **Cache:** `$WPK_HOME/ide/releases/<platform>/<commit>/`, for example
  `linux-x64/8a14f0cc…/`.
  - Download from the update API:
    `GET https://update.code.visualstudio.com/api/latest/server-<platform>-web/stable`
    returns `{"version": <commit>, "productVersion": "1.147.0"}`. The archive is then
    `https://update.code.visualstudio.com/commit:<commit>/server-<platform>-web/stable`
    (a 302 to a `.tar.gz`).
  - Extract into `<commit>.staging/`, check that `bin/code-server` exists and runs
    `--version`, then rename into place. A half-finished download is never used.
  - Seed the cache from `~/.vscode/cli/serve-web/<commit>/` when it is there, so the
    first start on a machine that already has releases needs no download.
- **The current release** is the newest complete entry, or `[ide] release = "<commit>"`
  to hold one.
- **Background check** every `[ide] check_hours` (default 24) on the board. It
  downloads the latest release ahead of time, so a restart never waits on a download.
- **Offline:** the check fails quietly and desks use what is cached.
- **First start with an empty cache:** the desk shows the existing waiting page as
  "Getting VS Code 1.147 (≈60 MB)…".
- **Garbage collection:** keep the current release, every release a live desk is
  running, and one previous release. Remove the rest.
- **Job hosts:** the releases directory sits beside `ide/servers/`, which is already on
  a filesystem both wpkd and the exec host can see. The job runs
  `releases/<host platform>/<commit>/bin/code-server`.
  - When the host's platform isn't cached, `ide_job` reports it, and the board
    downloads that platform before requeueing.
  - `code` no longer has to be on the exec host's `PATH`.

### 4. The desk runs `server-main` directly

`Backend.argv()` becomes:

```
releases/<platform>/<commit>/bin/code-server
  --socket-path <sock>
  --server-base-path /ide/<key>
  --without-connection-token
  --accept-server-license-terms
  --server-data-dir <data>
```

That is the exact command `serve-web` runs today, minus `serve-web`. It is wrapped by
`with_desktop` as before.

Checked on 2026-11-18 with 1.147.0 standalone:

| path | result |
|---|---|
| `/ide/<key>/` | 200 |
| `/ide/<key>/?folder=…` | 200 |
| `/ide/<key>/stable-<commit>/` | 200 |
| `/ide/<key>/_vscode-cli/mint-key` | 404 (see §5) |

- `launch_id` records `release` when the desk *starts*, not when the page is first
  seen.
- `[ide] backend`: `"server"` becomes the new default, and `"openvscode-server"` is
  unchanged. `"serve-web"` is accepted as an alias for `"server"`, with a one-line
  deprecation note from `wpk setup`.

### 5. The board serves `_vscode-cli/mint-key`

`serve-web` gives the workbench a 32-byte key for its secret storage, which holds
extension sign-ins. The protocol is:

- The browser gets an HttpOnly cookie `vscode-cli-secret-half` (32 random bytes,
  base64) and a cookie `vscode-secret-key-path` pointing at the endpoint.
- `POST <base>/_vscode-cli/mint-key` returns 32 bytes made from the cookie half and a
  server-side half.

The board implements it in `proxy_http`, next to `__wpk/vis`:

- The server half is `servers/<key>/secret` (mode 0600, made once).
- The board sets the cookies on the workbench page response.
- The returned key is `HMAC-SHA256(server half, client half)`.

Check first whether `serve-web`'s derivation can be reproduced: its server half lives
in the CLI data dir. If it can, existing sign-ins carry over. If not, each extension
asks for sign-in once after the switch.

### 6. Updates, idle stop and restart

- **No update while a desk runs.** The release is fixed by the command line, so there
  is nothing to drift.
- **Update waiting:** `desk.release != current release`. Shown on the desk card and on
  the packet page.
- **[Restart now]** (`act` op `ide-restart`):
  1. Collect what a restart ends: terminals, with the `claude`/`codex` processes under
     the server (reuse `ide_stranded`'s process-tree walk), plus the last client
     activity.
  2. Show it and ask for confirmation.
  3. `_stop_now`, then start on the current release.
  4. Open tabs reload themselves: the board answers the old release's paths with a
     page that reloads to `/ide/<key>/`.
- **Idle stop no longer kills agents:** `_idle_loop` skips a desk with a live
  claude/codex in its tree. Today idle stop ends them silently, which is the same harm
  as the update split. *Later:* only an agent that has written to its terminal
  (the pty's mtime) within `idle_minutes` counts. One idle at its prompt held a
  server for days, and enough of them filled `max_servers` with no tab open.

### 7. Moving existing desks over without losing sessions

At board start on the new code, for each desk with a live `serve-web` tree:

1. Find its `server-main` processes (`ide_stranded.servers`). Read each one's
   `--socket-path` from `/proc/<pid>/cmdline`.
2. Keep the server that holds agents or terminals, or else the pinned or newest one.
   Record it as the desk's server: socket, pid, release. From then on the board
   proxies to its socket directly, past `serve-web`.
   - This brings fw-hdl-sync's desk back as it is, Claude session included.
3. End the other servers when they have no agents. When they do, list them as
   stranded, as today.
4. When the adopted desk next stops, end the whole old tree, including the `serve-web`
   launcher and xproxy. It then restarts on the new design.

Desks of the same packet that had different path keys are merged at this point:

- The desk the packet's own key maps to is adopted.
- Any other desk for the packet with agents in it shows on the packet page as "Another
  VS Code for this packet (from before the update)", with [End it], until it is ended.
- New opens go only to the packet desk.

### 8. What goes away

- The release pin: `Backend.pins/release/pin/route`, and `PAGE_RELEASE` learning.
- `check_split`, and most of `ide_stranded` after migration. Keep the process-tree
  agent walk, which the restart prompt and idle stop use.
- Reap-by-launch special cases for reparented servers (`server-main` is now our own
  child).
- The `/serve-web/<40hex>/` regex.
- `setup.py`'s check that `code` is on `PATH` (replaced by a release-cache check).

## Not covered

- **Desktop VS Code (`vscode://`).** It runs in the user's own VS Code, not a server we
  start, so the lock can't cover it. The packet page already shows its presence. When a
  web desk for the same packet is live, the board warns that both are open, but doesn't
  block it.
- **One packet opened from two different `$WPK_HOME`s.** That would need a lock in the
  packet folder. Defer until multi-machine work needs it (`docs/multi-machine-plan.md`).

## Steps

Status (2026-11-18): all steps done. Live on this machine since the 18:41 restart.
Open follow-ups are under step 6 (board cards, tab reload).

- [x] 1. Release cache: `ide_releases.py` (latest, download, staging rename, seeding
      from serve-web's cache by hard links, GC). Tested with fake archives. A real
      download takes ~30 s and unpacks identical to serve-web's copy.
- [x] 2. `Backend.argv` runs `releases/<platform>/<commit>/bin/code-server`. The
      launch records `release` and `version` at start. Backend `"server"` is the
      default, `"serve-web"` is an alias, and `wpk setup` notes the rename. With no
      release yet, the page says "Getting VS Code" while one is seeded or downloaded.
- [x] 3. mint-key in the proxy. serve-web's recipe is SHA-256(server half ‖ browser
      half). Its server half (`~/.vscode/cli/serve-web-key-half`) is copied to
      `ide/secret-half`, so sign-ins carry over (checked against the live
      serve-web).
- [x] 4. Packet-keyed desks: `key_for_packet(wpid)`. Every `Open` has a wpid (root
      and clone opens use the project's), so the workspace, folder, worktree, clone
      and kickoff of one packet share one server.
- [x] 5. One server per desk (§2 as built), with the not-answering page.
- [x] 6. Update UI on the packet page:
      - a panel with the running version, its age, terminals and agents;
      - "VS Code X is ready", with what a restart ends;
      - **Restart** (op `ide-restart`, with `data-confirm` when agents run): ends
        the desk, starts it on the newest release, and says "reload its tab".

      The board gets new releases every `[ide] check_hours` (`keep_releases`) and
      garbage-collects them. `[ide] release` holds desks on a version.
      *Not done:* the same state on the board's cards, and a reload page for tabs
      on the old release (VS Code's own "reload" prompt shows).
- [x] 7. Idle stop and `max_servers` eviction skip a desk with a live claude/codex
      in it (`Backend._busy`).
- [x] 8. Migration:
      - a live serve-web desk is taken over at its server with agents, past
        serve-web;
      - a packet's old path-keyed desk keeps serving it while its server runs
        (`Backends._legacy`);
      - stopping a taken-over desk also ends serve-web's launcher (its `serve.pid`
        group).

      The other servers show as stranded, as before.
- [x] 9. Job backends run `releases/{platform}/<commit>/bin/code-server`.
      `ide_job` fills in the exec host's platform and downloads that build when it
      is missing (`for_this_host`).
- [x] 10. The pin is removed (`route`, `pin`, `pins`, `PAGE_RELEASE`). Stranded
      detection stays, keeping the server the board proxies to. The serve-web
      regex also matches `releases/`.
- [x] 11. Live check, 2026-11-18 18:41 UTC (`wpk serve --restart`):
      - **pssc-debug's open desk was taken over in place.** It was a serve-web desk
        on 1.147. Its launch got `server_pid` 903339, so the board proxies to that
        server, past serve-web. No restart.
      - **fw-hdl-sync could not be checked as planned.** Its 1.146 server and the
        Claude session in it were already gone, ended at 16:26 by the *old*
        board's idle stop. The tab could not connect, so the desk counted as
        idle, and the old `_stop_now` also ended the agents under the desk's
        servers. That is the harm step 7 removes.
      - **The same URL now opens a new desk on 1.147, from `ide/releases/`.** It
        was seeded from serve-web's cache by hard links and recorded
        `release`/`version` at start.
      - **The packet page panel** showed "VS Code 1.147.0 running 28 s", with no
        stranded servers.
      - **Restart** (`ide-restart`) gave a new launch and a new process, and left
        exactly one server for the desk.
