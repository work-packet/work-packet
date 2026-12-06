# Site packages: extending wpk for a site

A *site package* is an ordinary Python distribution that a site (a company,
a lab, a cluster) installs next to `wpk` to fit it to local systems: an
LLM gateway, a budget portal, a batch farm, a login flow. It plugs in
through entry points; nothing in `wpk` itself is patched. This guide lists
each extension point, its API, and how a site turns things on and off.

Every plugin call is guarded: a plugin that fails to import or raises is
reported (in `wpk doctor`, in the step's `meta.json`, or in its dash panel)
and never fails a step or breaks a page.

## 1. Entry-point groups

The groups are `work_packet.plugins.GROUPS`:

| Group | What it adds | Doc |
|---|---|---|
| `work_packet.harnesses` | a harness adapter (a `Harness` subclass) | harness.md §7 "Writing a harness" |
| `work_packet.starters` | a New-task starter | writing-a-starter.md |
| `work_packet.templates` | task templates (`*.wpt.md`) | §1.7 |
| `work_packet.cli` | a `wpk <group> <cmd>` command group | §1.1 |
| `work_packet.credentials` | a credential kind (renew command) | §1.2 |
| `work_packet.step_hooks` | code around each harness run | §1.3 |
| `work_packet.launch_hooks` | a harness child's environment, for every launch | §1.3b |
| `work_packet.cost` | a cost source for a step | §1.4 |
| `work_packet.budget` | a budget provider for wpkd | §1.5 |
| `work_packet.dash` | board panels and `/x/<name>/` routes | §1.6 |
| `work_packet.sched_backends` | a batch backend | scheduler.md §10 |

An entry point's value may be a class (made once, with no arguments) or an
instance. Names must not clash with built-ins (a harness called `claude`, a
backend called `lsf`, a command group called `check`); a clash is refused
and shown in `wpk doctor`. `work_packet.templates` is the exception: its
value is a function (§1.7).

### 1.1 Command groups (`work_packet.cli`)

```python
class Gateway:
    name = "gateway"                # default: the entry-point name
    help = "the site LLM gateway"
    def add_commands(self, parser):  # an argparse sub-parsers holder
        p = parser.add_parser("login", help="sign in")
        p.set_defaults(run=login)

def login(args, h):                  # h = the wpk home; None -> exit 0
    ...
```

Read the plugin's settings with `work_packet.plugins.table("gateway")`.
`wpk gateway login` runs `login(args, h)`. A group with no command prints
its help (rc 2). Plugin groups get their own heading in `wpk --help`.

### 1.2 Credentials (`work_packet.credentials`)

The store, `work_packet.credentials`, keeps one JSON file per credential in
`$WPK_HOME/credentials/` (directory 0700, files 0600; a loose mode makes it
`invalid`):

- `put(name, data, subject=None, expires=None)`, `get(name)` -> `Credential`
- `check(name)` -> `(status, note)`; `status(name)`: `ok`, `expired`,
  `missing`, `invalid`
- `mark(name, "expired"|"invalid"|"ok", note)`: a plugin that saw the
  credential refused says so, until the next `put`

A credential-kind plugin names what to run to renew it:

```python
class GatewayToken:
    names = ["gateway"]              # credentials it covers (default: its name)
    renew = "wpk gateway login"
```

wpkd polls the directory (mtime) each pass and calls
`credentials_changed(names, h)` on any loaded plugin of any group that has
it, filtered by that plugin's `credentials` list (absent = all), so a new
login is picked up without a restart. `wpk doctor` and `/sched` show a row
per credential (owner-only, never the data) with the renew command when it
is not `ok`. Checking `subject` against the home's owner is the plugin's job.

### 1.3 Step hooks (`work_packet.step_hooks`)

```python
class Proxy:
    def start(self, ctx): ...        # before the run; may change ctx.env
    def finish(self, ctx, res): ...  # after each run; a dict -> meta.json ext[name]
    def stop(self, ctx): ...         # always, once, after the last run
```

`ctx` (`work_packet.hooks.StepContext`) has `step_dir`, `wpid`, `step`,
`attempt`, `harness`, `model`, `env` (mutable) and `config` (the plugin's
`[plugins.<name>]` table). A nudged step runs twice:
`finish` is called after each run. A hook that raises gets
`ext[name] = {"error": ...}` and is not called again, except `stop`.

### 1.3b Launch hooks (`work_packet.launch_hooks`)

```python
class Credentials:
    def prepare(self, ctx):          # may change ctx.env; nothing else
        with open(ctx.config["file"]) as fp:
            ctx.env["ANTHROPIC_CUSTOM_HEADERS"] = fp.read()
```

Launch hooks run for **every** harness launch, so a value a site has to supply is
there however the harness is started, also after a board restart:

| `ctx.purpose` | the launch | runs in |
|---|---|---|
| `step` | a scheduled step | the executor (`wpk tick`, the runner, a job) |
| `studio` | a Studio chat turn | the board |
| `console` | a console chat turn | the board |
| `model-call` | the scribe's and brief's drafts, a Studio session's summary | the board |

`ctx` (`work_packet.hooks.LaunchContext`) has:
- `harness` and `purpose`.
- `env`: the environment of this one child, which the hook may change.
- `wpid`, `project_dir` and `cwd`, where known (None on a `model-call` that has
  no packet).
- `config`: the plugin's `[plugins.<name>]` table.

When it runs: after the parent's environment and the harness configuration
(`[harnesses.<name>] env` and `env_file`) are in `env`, and just before the
launch. On a step that is before the step hooks' `start` (§1.3), so they see
what it added. There is no step number on the board's launches: keep step
telemetry in a step hook.

Each launch has its own copy of the environment. What a hook adds reaches that
child only, never the board's or the executor's own environment.

Use it for values `env_file` cannot hold, such as a header list with newlines.
The site plugin owns the names, the storage format and the file's permissions.

A hook that raises is skipped, and the launch goes ahead without what it would
have added. stderr gets `wpk: launch hook <name>: <error type>`, without the
error's message, which could hold a value. Hooks run in entry-point order. The
entry point's value may be a class, an instance, or a plain function taking `ctx`.

### 1.4 Cost sources (`work_packet.cost`)

```python
class GatewayCost:
    def cost(self, meta, step_dir):  # None | a number | {usd, basis?, source?}
        bill = meta.get("ext", {}).get("gateway") or {}
        return bill.get("usd")
```

`meta` is the meta.json about to be written (`tokens`, `model`, `route`,
`ext`). Plugins are asked in entry-point order; one that raises is skipped
(a line on stderr).

Called after the hooks' `finish`, so it may read `meta["ext"]` (a gateway's
own bill for the step, say). The first answer wins and sets
`meta["cost"] = {usd, basis, source, harness_usd}` (basis defaults to the
plugin's name). With no answer the cost is priced from the profile's
`price` table (basis `priced`) if it has one, else the harness's own
figure (basis `harness`). `wpk
stats --by basis` and the dash mark totals that mix bases with `*`.

### 1.5 Budget providers (`work_packet.budget`)

```python
from work_packet.sched.budget import BudgetProvider, BudgetReading, NeedsLogin, Unavailable

class Portal(BudgetProvider):
    credential = "gateway"           # for the renew command on NeedsLogin
    def changed(self): return True   # cheap; polled every 5 min
    def read(self):                  # BudgetReading, or raise NeedsLogin / Unavailable
        return BudgetReading(amount=500, spent=120.5, period_start=..., period_end=...,
                             tz="America/Los_Angeles", as_of=..., stage="25%",
                             blocked=False, url="https://portal/...", notes=[])
```

Turn it on in config:

```toml
[sched.budget]
measure = "provider"
provider = "portal"
route = "key@gateway.example.com"  # glob on a step's account@host
stale_after = "6h"
```

wpkd reads when `changed()` says so, after an error, or hourly, and caches
the reading in `<home>/sched/budget-reading.json`. Spent = the reading's
`spent` plus local cost of matching steps started after `as_of`. A
`blocked` reading holds every class; a stale one (error, older than
`stale_after`, past its period) lets only high and urgent work through.
`/sched` shows the reading and, on NeedsLogin, the renew command. The read
runs in the wpkd loop, so a slow portal delays a pass: keep `read()` fast
and give it a timeout. Several homes using one portal each poll and cache
it on their own (there is no shared lock).

### 1.6 Dash panels and routes (`work_packet.dash`)

```python
class Board:
    public = False                   # default: only the home's owner sees it
    templates = "/path/or/jinja-loader"   # default: <package>/templates
    def panels(self, slot, ctx):     # slot: overview | sched | settings
        if slot == "sched":
            return ("Gateway", "gateway_panel.html", {"left": 12.5})
    def routes(self):                # Starlette routes, served at /x/<name>/
        return [Route("/", page)]
```

`panels` returns `(title, template, data)`, a list of them, or None. `ctx`
has `home`, `request`, `principal` and, on `settings`, `project`. The
board's templates come after the plugin's, so a panel may extend
`base.html` or import board macros. Everything sits behind the board's
Guard (Host check, CSRF on POST); the CSP is unchanged, so panels carry no
scripts. A failing panel shows its error in place. Panels are not shown on
the empty-home welcome page.

### 1.7 Task templates (`work_packet.templates`)

A package can ship task templates (`<name>.wpt.md`, docs/prompt-intake.md §4)
the way it ships agent skills. The entry point is a function with no
arguments that returns the directories holding them, as absolute paths (one
path is also accepted). Like `agent.skills`, it must be cheap and have no side
effects.

```toml
[project.entry-points."work_packet.templates"]
acme = "acme_wpk.templates:get_template_dirs"
```

Packaged templates rank below `$WPK_HOME/templates/` and a board's
`templates/`: one there with the same name wins, so you change a packaged
template by copying it, never by editing the installed file. `wpk template
list` marks them `(package <plugin>)`, and `wpk template check` checks them
with the rest. A function that raises is listed as a broken template; one
that does not load is shown in `wpk doctor`, like any plugin.

## 2. Turning plugins on and off

```toml
[plugins]
enable = ["acme-wpk"]            # only these (entry-point or distribution names)
disable = ["acme-wpk-budget"]    # never these; disable wins

[plugins.gateway]                # the plugin's own table: plugins.table("gateway")
url = "https://gateway.example.com"
```

One distribution name covers every entry point of that package. A disabled
plugin is listed in `wpk doctor` but not imported. `wpk doctor` shows one
row per plugin (ok, disabled, or the load error).

## 3. The site config layer

A site config is read under each home's `config.toml`:
`$WPK_SITE_CONFIG` if set (set but empty = none), else
`/etc/wpk/config.toml`. Tables merge key by key; the user's file wins,
except for keys the site locks:

```toml
[site]
locked = ["sched.backend", "harnesses.claude.env.ANTHROPIC_BASE_URL"]

[harnesses.claude]
env = { ANTHROPIC_BASE_URL = "https://gateway.example.com" }
env_file = "~/.wpk-gateway.env"   # KEY=VALUE; refused unless 0600

[sched]
backend = "lsf"
```

A locked key is forced to the site's value; `wpk doctor` names the site
file and warns about each user override it ignored. Per-home harness
environment (`[harnesses.<name>] env` / `env_file`) is in harness.md §3;
the step's route (`account@host`, never the key) goes into `meta.json`
and `wpk stats --by route`.

## 3a. The IDE's transport

`[sched.ide] transport = "mtls"` (scheduler.md §8.1) makes the IDE job serve
on a unix socket behind a TLS 1.3 relay that accepts only wpkd's pinned client
certificate. A site that shares exec hosts between users should set it, and
lock it (`[site] locked = ["sched.ide.transport"]`).

## 3b. The desktop's environment

`[desktop.env]` (desktop.md §5.3) holds the variables set alongside
`DISPLAY` in every IDE server that has a desktop. A site sets them here so
its tools behave under Xvnc, and can lock them:

```toml
[desktop]
enabled = true

[desktop.env]
QT_X11_NO_MITSHM = "1"
LIBGL_ALWAYS_SOFTWARE = "1"

[site]
locked = ["desktop.env.QT_X11_NO_MITSHM"]
```

wpk's own defaults (`SSH_ASKPASS_REQUIRE = "never"`, `NO_AT_BRIDGE = "1"`,
`QT_XCB_NO_MITSHM = "1"`) sit
under the site's values. The environment actually applied is written to
`desktop.env.json` in the server's directory.

## 4. Job sizes

A size in `[sched.sizes.<name>]` (scheduler.md §5.2) may carry, beyond
`cpus`, `mem`, `time`, `partition`/`queue` and `extra`:

| Key | Meaning |
|---|---|
| `resources` | LSF `-R` text, merged with wpk's own (select and-ed, rusage joined, span replaced) |
| `constraint` | SLURM `--constraint` |
| `env` | shell lines run on the node before `wpk step` (SLURM node script; not used by LSF yet) |
| `label`, `description` | shown in pickers and the step prompt's size list |

```toml
[sched.sizes.xl]
cpus = 16
mem = "64G"
resources = "select[type==X86_64] rusage[tmp=20000]"
env = "module load questa/2026.2"
label = "X-large"
description = "full-chip sims"
```

## 5. An example site package

```toml
# pyproject.toml of acme-wpk
[project]
name = "acme-wpk"
dependencies = ["work-packet"]

[project.entry-points."work_packet.cli"]
gateway = "acme_wpk.cli:Gateway"

[project.entry-points."work_packet.credentials"]
gateway = "acme_wpk.creds:GatewayToken"

[project.entry-points."work_packet.step_hooks"]
gateway = "acme_wpk.hooks:Proxy"

[project.entry-points."work_packet.launch_hooks"]
gateway = "acme_wpk.creds:Credentials"

[project.entry-points."work_packet.cost"]
gateway = "acme_wpk.cost:GatewayCost"

[project.entry-points."work_packet.budget"]
portal = "acme_wpk.budget:Portal"

[project.entry-points."work_packet.dash"]
acme = "acme_wpk.dash:Board"

[project.entry-points."work_packet.sched_backends"]
farm = "acme_wpk.farm:Farm"

[project.entry-points."work_packet.harnesses"]
acme-agent = "acme_wpk.agent:AcmeAgent"

[project.entry-points."work_packet.templates"]
acme = "acme_wpk.templates:get_template_dirs"
```

Install it into the same environment as `wpk`, then run `wpk doctor`: each
plugin should show as loaded.

## 6. Developing and testing a plugin

- Install the package editable into wpk's environment
  (`pip install -e .`); entry points are read once per process, so restart
  `wpk dash` and wpkd after a change.
- `wpk doctor` lists every plugin: `ok`, `disabled`, or the import error /
  name clash. A broken harness or backend also gets its own row.
- Try a site config without touching `/etc`: `WPK_SITE_CONFIG=./site.toml
  wpk doctor`.
- In tests, patch `importlib.metadata.entry_points` to return your entry
  points and call `work_packet.plugins._reset()` (also reset by
  `work_packet.harness._reset()`) so the groups are read again. wpk's own
  `tests/test_plugins.py` (`fake` fixture) shows the pattern for every group.
- Keep plugin calls quick and bounded: hooks, cost plugins and budget reads
  run inline in a step or in the wpkd loop.
- Never put secrets in config or `meta.json`: use the credential store
  (§1.2) or an `env_file` with mode 0600.
