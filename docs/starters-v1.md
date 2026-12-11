# Starters: ways to make a new packet (plan and status)

Started 2026-10-28. Follows `docs/run-binding-v1.md`: a new packet is a
folder (usually a clone) with `.work-packet/` and a card at its top. This
plan adds an extensible way to *start* one: from a folder, a repo URL, a repo
picked on a forge, an issue, and more over time, by hand or by automation.

## Why

Making a packet is mostly the same few moves in different orders: get a
folder (clone something), maybe make a branch, write the objective, put some
inputs in `state/`, remember where it came from. Each new path (an issue, a
PR review, a failing CI run, a plan item) should be a small piece of code
that *decides* those moves, not new plumbing that *does* them.

## Design

Three parts, each replaceable on its own:

### Recipe: what to make

A plain dict (JSON-able, so scripts can write one):

| key | meaning |
|---|---|
| `name` | project name |
| `dir` | parent directory; the packet folder is `<dir>/<name>` (or `folder`, explicit) |
| `clone` | `{url, ref?, branch?, share?[], tool?}`: clone `url` as the folder, check out `ref`, make and switch to `branch`; `tool` is `ivpm` or `git` (default: config `clone_tool`, else `ivpm`) |
| `objective` | the first instruction (`prompt.md`); none: held for setup |
| `inputs` | `[{name, text}]`: files put in the root's `state/` |
| `copy` | `[path]`: files or directories copied into the packet folder by their own names (refused if one is missing or already there) |
| `origin` | `{kind, url, title, ...}`: where it came from, kept in `project.toml [origin]` and shown on the dashboard |
| `model`, `harness`, `extra` | as `wpk new` |
| `hold` | true: held for setup even with an objective (look first, then hand off) |
| `board` | the board it goes on (default `main`); New packet from a board's page fills it in |

### Maker: one way to carry a recipe out

`starters.make(recipe)`: check the name and folder first (nothing made on a
refusal), clone, check out, branch, `project.new(packet=True)`, inputs,
origin. If anything fails after the clone, the clone it made is removed.
`starters.preview(recipe)` says what `make` would do, without doing it.

The clone tool (dash-create-progress-design.md, 2026-11-05):

- `ivpm`, the default, runs `ivpm clone [-b branch | -r ref] url folder`: the clone
  and its dependencies in one. A `ref` that is a branch on origin is then switched to
  (as `git checkout` leaves it). A new `branch` at a `ref` is `-r ref` then
  `git switch -c branch`, after asking `git ls-remote` whether the branch exists.
- `git` runs `git clone`, the checkout, then `ivpm update` when the clone has an
  `ivpm.yaml` and no `packages/`.
- `ivpm` falls back to `git` when ivpm is not installed, when the recipe has `share`
  links (they must exist before the update), or when `git ls-remote` cannot answer.

`make(recipe, progress=fn)` calls `fn` with each step (`clone`, `branch`, `deps`,
`files`, `board`), each line its commands print, git's progress, and IVPM's
packages and tasks as read from its plain-text output (`progress.IvpmTranscript`).
`wpk new` prints the steps on stderr. The dash's Create runs `make` as a background
job (`dash/newjobs.py`) and shows them in a panel on the page; the job's log is
`$WPK_HOME/runs/create/<id>.jsonl` (`/new/job/<id>/log`).

### Starters: ways to fill a recipe

A starter has a `name`, a `title`, a list of `fields` (each with a kind:
`text`, `textarea`, `repo`, `issue`, `project`, …) and `recipe(values)`. Fields
of a browsing kind are filled by `search(field, query, values)` (a list of
choices), which the dashboard calls as you type.

Built in: `folder` (a plain or existing folder), `clone` (a repo path, URL,
or a repo picked on a forge), `issue` (an issue on a forge: clone its repo,
branch `wpk/<n>-<slug>`, the issue as objective and input). More come from
Python entry points (group `work_packet.starters`), so a new path is a
package, not an edit here.

### Forges: where repos and issues come from

`config.toml`:

```toml
[[forge]]
name = "home"                 # how it is shown and named in recipes
kind = "forgejo"              # forgejo | github
url = "https://forge.example"
token_env = "FORGEJO_PAT"     # the token is read from the environment, never stored

[[forge]]
name = "github"
kind = "github"               # token: token_env, else GITHUB_TOKEN, else `gh auth token`
```

With no `[[forge]]`, GitHub is offered when a token is found. A forge lists
and searches repos and issues, reads an issue with its comments, and gives
a repo's clone URL. Tests use a fake forge.

### Automation

The same recipe from anywhere:

- `wpk start <starter> key=value… [--dry-run]`: fills a starter's fields from
  the command line, prints the recipe, makes it.
- `wpk start --recipe file.json` (or `-` for stdin): a recipe written by a
  script.
- the dashboard: New task picks a starter and fills its fields (with
  browsing), shows the preview, makes it.
- *watchers* on a board, which poll issue trackers and start a packet per
  new issue (below).

No `POST /api/new`: the board takes only same-origin browser requests with
its CSRF token, and a credential for scripts is more to guard than it is
worth. Scripts on the machine use `wpk start --recipe -`; remote ones, ssh.

### Watchers: a board polls issue trackers

A board covers a piece of work that often spans several repos, so a watcher
belongs to a board and watches any number of repos, on any forges.
`boards/<board>.toml` (`main` too: `boards/main.toml` may hold just
watchers):

```toml
[[watch]]
name = "bugs"
repos = ["home:mballance/dv-solve", "github:fvutils/*"]   # owner/*: all its repos
labels = ["wpk"]          # open issues with all of these labels
dir = "~/work"            # where the packet folders go (required)
every = "15m"             # how often to poll (default 15m)
hold = true               # held for setup (default); false: the runner starts it
from = "dv-solve-base"    # copy this project's setup (optional); model, harness too
max_new = 5               # at most this many packets per poll (default 5)
pr = "draft"              # off (default), draft or ready: open a pull request when one completes
propose = false           # true: put each new issue in the Inbox for you to accept (docs/collaboration.md W8)
enabled = true
```

Each new issue becomes a packet made by the `issue` starter (its own repo
cloned, branch `wpk/<n>-…`, the issue as objective and input), put on the
board. The runner in the board's server polls (one per home, by its lease,
so two servers never make the same packet); `wpk watch poll` polls by hand
or from cron. What a watcher has seen is kept in
`$WPK_HOME/watch/<board>.<name>.json`; an issue already the origin of a
registered project is never made twice, even if that file is lost. A failed
issue is kept with its error and tried again next poll.

Later, *sub-boards*: a board that is a slice of another (e.g. a sub-board
per repo under an org's board), so a watcher on `github:fvutils/*` can file
each issue on its repo's sub-board. For now one watcher files on one board;
`owner/*` covers an org.

An issue whose work needs *several* of the board's repos at once needs a
packet with sibling clones: that waits for R7 (run-binding-v1.md). Until
then the packet clones the issue's repo, and the objective names the
board's other repos.

### Hand-off: a pull request

A packet that came from a forge hands its work back the way a person would:
push its branch, open a pull request into the repo's default branch.

- **What goes up:** the branch the starter made (`[origin] branch`, else
  the one checked out), into `[origin] base` (else the repo's default
  branch). Title: the issue's title (else the report's outcome); body:
  `Closes #n` for an issue, the report's outcome, body and deliverables,
  and the packet's name.
- **Refused, with the reason, before anything is pushed:** not from a forge,
  not a git clone, on the base branch or a detached HEAD, changes not
  committed (untracked files are left alone), or no commits beyond the base.
- **Pushing:** `git push -u origin <branch>`, never forced, with the
  clone's own credentials. The API call uses the forge's token
  (`token_env`), which needs write access to pull requests.
- **Once:** the pull request is kept in `project.toml [pr]` (url, number,
  branch, base, opened) and shown under the project's name. Opening again
  pushes the new commits and finds the same pull request (by its branch)
  instead of opening a second.
- **By hand:** `wpk pr <project> [--draft] [--dry-run]`; on the project page,
  "Open PR" / "Draft PR", then "Push to PR #n".
- **By itself:** a watcher with `pr = "draft"` or `"ready"`. When a packet
  it made is COMPLETED (not failed) and has no `[pr]`, the runner opens one
  (`pr.sync`, every minute beside the watchers). A failure is kept in the
  watcher's state (`pr_failed`), logged, and not retried by itself; opening
  it by hand clears it. Forgejo has no draft flag, so a draft there is a
  `WIP:` title.

With `hold = false` and `pr = "draft"`, a watcher runs the whole loop:
issue → packet → steps → draft pull request, and a person reviews the pull
request, not the packet. Forge review comments back into the packet (a new
task from the review) is the next step of this loop.

## Steps

- [x] S1. Recipe, maker, starter registry; `folder` and `clone` (path or
  URL) starters; `wpk start`; the dashboard's New task built from the
  starters; `[origin]` in `project.toml`.
- [x] S2. Forges: `[[forge]]`, GitHub and Forgejo clients; repo search in
  `clone`.
- [x] S3. `issue` starter: issue search, the objective from the issue, the
  issue and its comments as an input, the branch; origin shown on the
  dashboard.
- [x] S4. Automation: `wpk start --recipe` and entry-point starters.
- [x] S4b. Starter guide (`docs/writing-a-starter.md`). `POST /api/new`
  dropped (above).
- [x] S5. Watchers: `[[watch]]` on boards, label filter on the forges'
  issue lists, `watch.py` (poll, dedupe, make, put on the board), the
  runner polls, `wpk watch [list|poll]`, shown on the board page with
  "Poll now"; `owner/*` for all of an org's repos.
- [x] S6. Hand-off as a pull request: `pr.py` (`open_pr`, `sync`), forges'
  `pull_for`/`open_pull`, `[pr]` in `project.toml`, `wpk pr`, "Open PR" on
  the project page, watchers' `pr = off|draft|ready`.
- [ ] S7 (later). Review comments on the pull request back into the packet
  as a new task; multi-repo issue packets (with R7); sub-boards (a watcher
  files each issue on its repo's sub-board); `wpk done` (R8) checks the
  pull request is open or merged instead of only "pushed".

## Status

- 2026-10-28: plan written.
- 2026-10-28: S1–S3 built. `src/work_packet/starters/` (recipe, `check`,
  `preview`, `make`, registry; built-ins in `builtin.py`),
  `src/work_packet/forges.py` (GitHub, Forgejo), `wpk start`, the
  dashboard's New task (a tab per starter, search as you type via
  `/new/search`, a preview with the objective editable, then Create; held for
  setup unless "hand it to the runner" is ticked), `[origin]` shown under
  the project's name. `tests/test_starters.py` uses a fake Forgejo. Tried
  live (dry run) on GitHub: `wpk start issue repo=github:fvutils/pyvsc
  issue=280 --dry-run`. Suite 791 passed. The home Forgejo needs a
  `[[forge]]` entry in `~/.work-packet/config.toml` (not added).
- 2026-10-28: S4 and S5 built. `docs/writing-a-starter.md` (its example
  run end to end). `POST /api/new` dropped (scripts use `wpk start
  --recipe`). Watchers: `[[watch]]` in `boards/<board>.toml`
  (`schema.validate_watches`, kept apart from the board's own validation so
  a bad watcher never hides a board), `src/work_packet/watch.py` (poll with
  a lock, dedupe by state file and by registered projects' `[origin]`, new
  issues before retries, `max_new`, the packet put on the board, the board's
  other repos named in the objective), a `wpk-watch` thread in the
  in-server runner (every 60s, polls those due), `wpk watch [list|poll
  [board[/name]] [--dry-run]]`, a Watchers table on `/b/<board>` with "Poll
  now" (`POST /b/<board>/watch/<name>/poll`). Forges: `labels=` on issue
  lists, `owner_repos`. Tests in `tests/test_starters.py` (10).
- 2026-10-28: S6 built: hand-off opens a pull request (above). The issue
  starter now keeps `branch` and `base` in `[origin]`. Tests: `test_pr`,
  `test_pr_by_a_watcher_and_the_page` (a fake Forgejo that takes pull
  requests; the push goes to a local repo). Suite 796 passed. Not tried
  live: needs the home Forgejo's `[[forge]]` entry and a token with write
  access.
- 2026-10-28: `board` in recipes: New packet on a board's page opens with that
  board chosen (a Board select in the form; `wpk start … board=<b>`);
  watchers use it too. Default model now `claude-opus-5-5`
  (`schema.CONFIG_DEFAULTS`); the four projects that followed the old
  default (e7-1, e7-2, e7-3, fw-proto-axi) were pinned to Haiku first with
  `wpk set`, so they did not change.
