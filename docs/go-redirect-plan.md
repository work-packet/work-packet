# go.html: a user-only redirect to your running dash

**Goal:** you bookmark one address, and it takes you to your running dash. You
never need to know the port. It needs nothing from root: just a static page in
your home, served by the host's authenticated file server, which reads files as
the signed-in user.

- On our hosts, the file server is the 8443 share in `it-bringup-plan.md`
  Phase 10.
- At work, the existing file server already reads files with user permissions.

A root redirect service is planned for later. It will sit beside this redirect,
not replace it.

## Status

- [ ] G1. wpkd writes `go.html` and `go.json` (wpk code)
- [ ] G2. The page probes the dash and handles a stopped server (wpk code)
- [ ] G3. Per-user port, stable across restarts (wpk code)
- [ ] G4. Docs and tests
- [ ] G5. Check it on a9550 through Phase 10's file server, and at work

### Status notes

- 2026-12-05:
  - Plan written.
  - A hand-made `~/.wpk/go.html` already exists. It reads
    `server.json`, which is mode 600. The current 8443 share runs as root
    without any login, and it refuses that file with a 403, so the page
    reports "not found".
  - That share also serves everything else under `/home`, SSH private keys
    included. It is being replaced (Phase 10).

## Design

### Files (G1)

wpkd writes two files in the home on every start, each with an atomic write:

- `go.html` is a static page shipped in the package (`dash/static/go.html`).
  It is copied only when its content changed.
  - Mode 600. The file server reads it as you, and nobody else needs it.
- `go.json` carries only what the page needs:

  ```json
  {"state": "running", "host": "a9550", "started": "2026-12-05T21:36:04Z",
   "urls": ["https://a9550.perch-char.ts.net:7878/"]}
  ```

  - Mode 600.
  - Only the https tailnet or network URLs are listed. A loopback URL is no
    use to a browser on another machine.
  - `server.json` keeps the pid, socket, channel and poke details, and the page
    never reads it.

When wpkd stops cleanly, it rewrites `go.json` with `"state": "stopped"` and a
`stopped` time. It does not delete the file, so the page can say when the
server stopped.

The files are written into the home, not into a project. On a home shared over
NFS, the state host's wpkd is the one that writes them. The URLs hold that
host's name, so a page served by another host's file server still sends you to
the right machine.

### The page (G2)

1. Fetch `go.json` with `cache: 'no-store'`. If that fails, say so and show the
   file's URL, so a permissions problem is easy to see.
2. If `state` is `stopped`, show "Your dash on <host> stopped at <time>", with
   the start command (`systemctl --user start wpkd`).
3. Otherwise, probe each URL in turn:
   - The probe is a `no-cors` fetch of `<url>healthz` with a 3 s timeout.
   - An opaque response means the server answered. A network error means it
     did not.
   - Go to the first URL that answers.
4. If nothing answers (wpkd died without rewriting `go.json`), show "Your dash on
   <host> isn't answering. It was started at <time>", with the same start
   command.
5. A path after `#` carries over: `go.html#/b/main` goes to `<url>b/main`.

The page has no build step and no external scripts, and it works offline with
nothing but `go.json`.

### Port (G3)

Today every wpkd defaults to port 7878, so two users on one host collide. The
fix is a new default, `[server] port = "auto"`:

1. Use the port remembered in `<home>/run/port`, if it is free.
2. Otherwise use 7878, if it is free.
3. Otherwise ask the OS for a free port.
4. Remember the result in `<home>/run/port`.

A numeric `port` still means exactly that port, as it does today. A stable port
matters because the browser keys its storage to scheme, host and port, and so
does the web VS Code trust. The `wpk url` and `wpk ssh` lines already read the
port from `server.json`.

At most one dash per user is already the rule: wpkd holds `runner.lock`. A
standalone `wpk dash` (loopback only) never writes `go.json`.

### Not in scope

- The root redirect service (one address for every user, with identity taken
  from tailscale). It comes later and can read the same per-user state.
- Going from one host's page to the dash on a different host's home.

## Tests (G4)

- `go.json` is written on start with only the public URLs, and it is mode 600.
- On a stop, `go.json` says `stopped`. On a restart, it is overwritten.
- `go.html` is refreshed when the packaged copy changes, and left alone
  otherwise.
- The port picker covers four cases: a remembered free port, a remembered port
  now taken, 7878 taken, and an explicit numeric port.
- The page's logic (state, probe, hash path) is kept in a small function that a
  test can run under node, if node is available, and the test is skipped
  otherwise.
- Docs: a short section in `server.md` §6, and the command in `wpk url`'s
  output: "bookmark https://<file server>/<user>/.wpk/go.html".
