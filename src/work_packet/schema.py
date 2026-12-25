"""Validation of every file format in docs/spec.md.

Each ``validate_*`` function takes parsed data and returns a list of
``Problem(field, msg, level)``. They never touch the filesystem; cross-file
consistency is in ``check.py``.
"""

import functools
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from . import clock

FORMAT_VERSION = "0.2"

STATES = ("RUNNABLE", "SLEEPING", "NEEDS_INPUT", "PAUSED", "COMPLETED", "FAILED")
RESERVED_STATES = {"WAITING": "Stage 3"}

STATUS_FIELDS = (
    "wpk", "wpid", "project", "state", "step", "attempts", "parent",
    "spawn_key", "children", "resume_expr", "wake_at", "model", "reason",
    "updated", "next_size", "next_mem_mb", "stopped", "seen", "children_seen", "waiting_on", "wait_mode",
    "taken_by", "taken", "lifecycle", "autonomy", "review", "owner", "with_parent",
)
# next_size: docs/scheduler-plan.md decision 4; stopped, seen: docs/overview-recent.md §2;
# children_seen, waiting_on, wait_mode: docs/waiting-v1.md §4; taken_by, taken: the studio's
# take (docs/studio-plan.md P0.1); lifecycle, autonomy, review, owner: docs/collaboration.md §4
STATUS_OPTIONAL = ("next_size", "next_mem_mb", "stopped", "seen", "children_seen", "waiting_on", "wait_mode",
                   "taken_by", "taken", "lifecycle", "autonomy", "review", "owner",
                   "with_parent")
# The person's facts about a packet (docs/collaboration.md §4.1, §4.4). No lifecycle
# field is a packet from before them: a finished one counts as done.
LIFECYCLES = ("open", "done", "dropped")
AUTONOMIES = ("manual", "handoff", "runner")
REVIEWS = ("each", "failure", "never")
# Why a PAUSED packet is paused, where the code names one (the scheduler's caps
# and pause requests name their own).
REASON_SETUP = "setup"            # made without an instruction (project.py)
REASON_BY_HAND = "by hand"
REASON_NEW = "created with --paused"
REASON_STUDIO = "studio"          # taken for the studio (executor.take)
REASON_HELD = "held"
REASON_DONE = "done"              # marked done or dropped while the runner had it
REASON_CLAIMED = "claimed"        # opened in VS Code: yours until you hand it back

MEMENTO_FIELDS = ("resume", "reason", "ask", "spawn", "item", "size", "compute",
                  "follow_ups", "send", "review", "answer", "rules")
ITEM_MAX = 80
MEMENTO_LATER = {"every": "Stage 2", "wait": "Stage 3"}
SPAWN_FIELDS = ("name", "instruction", "copy", "model")

PERMISSION_MODES = ("acceptEdits", "auto", "bypassPermissions", "dontAsk",
                    "manual", "plan")

CONFIG_DEFAULTS = {
    "model": "claude-opus-5-6",
    "harness": "claude",              # harness.md §3
    "max_concurrent": 1,
    "step_timeout": "120m",
    "max_attempts": 3,
    "step_budget_usd": 1.00,          # AGENT_BUDGET_USD when Agent is allowed
    "step_context_tokens": 80000,     # context.md C3; 0 = off
    "carry_session": False,           # context.md C4
    "carry_ttl": "55m",
    "carry_factor": 4.0,              # C4: fresh again at this multiple of O
    "budget_usd_per_day": 0,          # per project; 0 = no cap (docs/scheduler.md §4.5)
    "budget_quota_per_week": 0,       # share of the weekly quota per project; 0 = no cap
    "max_steps_per_hour": 0,          # per packet; 0 = no cap
    "max_step_budget_usd": 10.00,     # the most an answer's `sets` may raise step_budget_usd to
    "clone_tool": "ivpm",             # what clones a new packet's repo: ivpm or git
}
SERVER_DEFAULTS = {                   # server.md §6
    "port": 7878,
    "loopback": True,
    "tailnet": False,
    "auth": "tailscale",
    "allow": [],
    "tls": "off",
    "extra_hosts": [],
    "run": False,                      # dash-tasks.md §7: the runner in the server
    "listen": "",                      # "unix": $WPK_HOME/run/wpkd.sock, not 127.0.0.1 (§7.1);
                                       # "network": every address, with auth = "unix" (unix-login.md)
    "tls_cert": "",                    # tls = "files": your own certificate and key
    "tls_key": "",
    "session_days": 30,                # auth = "unix": how long a sign-in lasts
    "channel": True,                   # steps on any host send DFM events here (docs/dfm-relay-plan.md)
    "channel_port": 0,                 # its TCP port; 0: any free one
}
IDE_DEFAULTS = {                      # docs/vscode-plan.md §6
    "desktop": False,                  # vscode:// buttons (opt in)
    "web": False,                      # VS Code under the board's /ide/
    "backend": "server",               # VS Code's server, from wpk's releases (serve-web: same)
    "code": "",                        # openvscode-server's program; empty: `openvscode-server`
    "release": "",                     # hold desks on this commit (prefix) or version; empty: newest
    "check_hours": 24,                 # look for a new VS Code release this often; 0: never
    "ssh_host": "",                    # empty: you@ the board's name or MagicDNS name
    "desktop_link": "auto",            # auto | remote | local: the vscode:// link to follow
    "idle_minutes": 60,
    "max_servers": 8,                  # one server per open target; LRU idle one makes room
    "workspace_trust": False,          # V0 finding 4: the runner already runs this code
    "sessions": True,                  # Claude/Codex sessions in web VS Code on the board
    "sessions_poll_s": 5,              # docs/vscode-monitor-plan.md §2.4
    "sessions_keep_days": 30,
    "sessions_scribe": False,          # draft a status when a session ends (session-checkpoint.md)
    "scribe_idle_s": 1800,             # ... or has been idle this long
    "forward": True,                   # localhost links from web VS Code (port-forward plan)
    "hooks": True,                     # Claude Code hooks in packet folders (collaboration.md §4.3)
    "presence_ttl": 600,               # seconds a presence record counts (§4.2)
    "idle_escalate": 900,              # seconds before "Claude is waiting" needs you (§4.3)
}
DESKTOP_DEFAULTS = {                  # docs/desktop.md §0, §7.1
    "enabled": False,                  # IDE servers get a DISPLAY (started on demand)
    "wm": "auto",                      # auto | fvwm | xfwm4 | xfce | none
    "idle_min": 20,                    # X stops after this long with nothing connected
    "geometry": "1600x1000",           # the first size; the viewer resizes it
    "xvnc": "Xvnc",                    # TigerVNC's X server
    "env": {},                         # [desktop.env]: set wherever DISPLAY is (§5.3)
    "unset": ["SSH_ASKPASS"],          # removed from the environment, after env
    "apps": {},                        # [desktop.apps]: the tab's Apps menu (§7.1)
    "browser": "client",               # links open in: client (VS Code's $BROWSER) | desk (§5.4)
}
DESKTOP_WMS = ("auto", "fvwm", "xfwm4", "xfce", "none")
DESKTOP_BROWSERS = ("client", "desk")
CONSOLE_DEFAULTS = {                  # docs/console.md §3
    "model": "sonnet",                 # the agent's model; /model changes one conversation's
    "budget_usd": 1.0,                 # the most one reply may spend
    "max_actions": 5,                  # changing commands run at once per reply in read-write
    "max_running": 4,                  # replies at once, across conversations
    "timeout_s": 600,                  # a reply is stopped after this long
}
STUDIO_DEFAULTS = {                   # docs/studio-plan.md P0.4
    "chrome": "",                      # the browser for renders; empty: found on PATH
    "render_idle_minutes": 10,         # the headless browser is stopped after this long idle
    "kernel_idle_minutes": 30,         # the kernel exits after this long with no call (S2.1)
    "kernel_timeout_s": 120,           # a kernel call that runs longer stops the kernel
}
SCHED_DEFAULTS = {                    # docs/scheduler.md §10
    "backend": "local",                # local | slurm | lsf
    "cores": 0,                        # pool limits; 0 or "" = no limit
    "mem": "",
    "jobs": 0,                         # 0: max_concurrent; "auto": the nodes' room, under it
    "default_size": "look",
    "step_cpus": 0,                    # any project's steps may ask for sizes up to this many CPUs
    "spare_size": "look",              # background leaves room for one of these
    "backfill_for": "10m",
    "age_after": "4h",
    "max_pending": "30m",
    "unknown_grace": "2m",             # a just-submitted job the batch system does not list yet
    "poll": "",                        # empty: the backend's own (local 1s, batch 15s)
    "tz": "",
    "start_mode": "run",               # run | drain: when control.toml is missing
    "node_env": "",
    "sizes": {"look": {"cpus": 1, "mem": "6G"}},
    "budget": {},
    "slurm": {},
    "lsf": {},
    "ide": {},
}
SCHED_BACKENDS = ("local", "slurm", "lsf")
SCHED_CLASSES = ("urgent", "high", "normal", "low", "background")
SCHED_MODES = ("run", "drain", "stop")
LSF_SECTIONS = ("select", "order", "rusage", "span", "same", "cu", "affinity")


def lsf_sections(s):
    """Split an LSF ``-R`` string into ``[(section, body)]``. Text outside
    ``name[...]`` is a ``select`` expression (``type==X86_64``)."""
    out, i, n = [], 0, len(s)
    while i < n:
        m = _LSF_SECTION.match(s, i)
        if m and m.group(1) in LSF_SECTIONS:
            depth, j = 1, m.end()
            while j < n and depth:
                depth += {"[": 1, "]": -1}.get(s[j], 0)
                j += 1
            if depth:
                raise ValueError("unclosed %s[" % m.group(1))
            out.append((m.group(1), s[m.end():j - 1].strip()))
            i = j
            continue
        m = _LSF_FREE.match(s, i)
        if not m or not m.group(1):
            if s[i:].strip():
                raise ValueError("cannot read %r (sections: %s)" % (s[i:], ", ".join(LSF_SECTIONS)))
            break
        out.append(("select", m.group(1)))
        i = m.end()
    return out


_LSF_SECTION = re.compile(r"\s*([a-z]+)\[")
_LSF_FREE = re.compile(r"\s*([^\[\]]*?)\s*(?=\b(?:%s)\[|$)" % "|".join(LSF_SECTIONS))


SIZE_KEYS = ("cpus", "mem", "time", "partition", "queue", "extra", "resources", "constraint",
             "env", "label", "description")
SCHED_BUDGET_DEFAULTS = {             # §4; Q2
    "measure": "",                     # usd | tokens | quota | provider; empty: no budget
    "provider": "",                    # measure = "provider": the work_packet.budget plugin
    "route": "",                       # provider: count local steps of this route (glob)
    "amount": 0.0,
    "period": "week",                  # day | week | month (ignored for quota)
    "slack": 0.1,
    "hard_cap": 0.0,                   # 0: amount
    "default_step": 0.0,
    "cache_read_weight": 0.1,
    "stale_after": "6h",
    "tz": "",
    "shape": {},
}
SCHED_BACKEND_KEYS = {
    "slurm": ("bin", "partition", "account", "extra", "poll"),
    "lsf": ("bin", "queue", "project", "extra", "poll"),
    "ide": ("reserve", "run_limit", "slot", "transport", "closed"),
}
_MEM_RX = re.compile(r"^(\d+)([KMGT]?)$")
IDE_TRANSPORTS = ("tcp-token", "mtls")    # docs/scheduler.md §8.1
# "serve-web" is the old name of "server" (docs/ide-direct-server-plan.md)
IDE_BACKENDS = ("server", "serve-web", "openvscode-server")   # docs/vscode-plan.md §4.4
SERVER_AUTH = ("tailscale", "unix", "none")    # unix: docs/unix-login.md
SERVER_TLS = ("off", "tailscale", "self-signed", "files")   # server.md §2.3
SERVER_LISTEN = ("", "unix", "network")
# The default step budget when steps may run sub-agents (docs/waiting-v1.md §3.2).
AGENT_BUDGET_USD = 3.00

PERMISSION_DEFAULTS = {
    "allowed_tools": ["Read", "Write", "Edit", "Glob", "Grep", "Bash", "Agent"],
    "permission_mode": "acceptEdits",
}

JOURNAL_TYPES = {
    "step-start": ("step", "attempt", "model", "session_id"),
    "step-failed": ("step", "attempt", "why"),
    "step-nudge": ("step", "attempt", "why"),
    "limit-wait": ("step", "until"),  # the profile is held for a usage limit (limits.py)
    "commit-begin": ("step", "decision"),
    "commit-end": ("step",),
    "admin": ("op", "by"),
    "note": ("msg",),
    "handoff": ("by", "from", "to"),
    "config": ("by", "changes"),
    "seed": ("files",),               # docs/setup.md §10: the root filled from the project root
    "request": ("op", "id", "by"),    # docs/delegation.md: sent, received, done, cancelled
    "seen": ("by",),                  # docs/overview-recent.md §2: someone looked at it
    # docs/collaboration.md §4.5: an interactive session in the packet (hookcmd)
    "session-start": ("by", "session", "actor"),
    "session-end": ("by", "session", "actor"),
    "turn-waiting": ("session", "since"),   # waited for you idle_escalate (attention.log_waits)
    # docs/collaboration.md W7, §5.4: jobs (jobs.py) and splits (split.py)
    "job-start": ("job", "cmd", "by"),
    "job-end": ("job", "exit"),
    "split": ("to", "by"),
    "deliver": ("by", "do", "ok"),          # docs/agent-dispatch.md §5.4
    "dispatched": ("by", "made"),           # §5.2
}
DECISION_FIELDS = ("state", "resume_expr", "wake_at", "reason", "model",
                   "summary", "spawn")
DECISION_SPAWN_FIELDS = ("name", "wpid", "spawn_key", "instruction", "copy",
                         "model")

_WPID_RX = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_NAME_RX = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_TS_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_DUR_RX = re.compile(r"^(\d+)([smh])$")
_STEP_DIR_RX = re.compile(r"^(\d{4,})(?:\.failed-(\d+))?$")


@dataclass(frozen=True)
class Problem:
    field: Optional[str]
    msg: str
    level: str = "error"     # error | warning


def _err(field, msg):
    return Problem(field, msg, "error")


def _warn(field, msg):
    return Problem(field, msg, "warning")


# --- scalar types ---------------------------------------------------------

def is_wpid(v):
    return isinstance(v, str) and bool(_WPID_RX.match(v))


def is_name(v):
    return isinstance(v, str) and bool(_NAME_RX.match(v))


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def is_timestamp(v):
    if not isinstance(v, str) or not _TS_RX.match(v):
        return False
    try:
        parse_timestamp(v)
    except ValueError:
        return False
    return True


def format_timestamp(dt):
    """The one way the executor writes a time: UTC, seconds, ``Z``."""
    if dt.tzinfo is None:
        raise ValueError("format_timestamp needs an aware datetime")
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@functools.lru_cache(maxsize=8192)
def parse_timestamp(v):
    """``2026-10-21T18:02:11Z`` -> aware UTC datetime (immutable, so cached: a board
    parses the same few thousand stamps on every build). Raises ValueError."""
    return datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def parse_duration(v):
    """``"20m"`` -> 1200 seconds. Raises ValueError."""
    m = _DUR_RX.match(v) if isinstance(v, str) else None
    if not m:
        raise ValueError("expected a duration like 90s, 20m or 2h, got %r" % (v,))
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)]


def parse_age(v):
    """A duration that may be in days too (``"7d"``), for how far back to look."""
    if isinstance(v, str) and re.match(r"^\d+d$", v):
        return int(v[:-1]) * 86400
    return parse_duration(v)


def is_zone(v):
    if not isinstance(v, str):
        return False
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(v)
    except Exception:
        return False
    return True


def step_dir_name(n):
    return "%04d" % n


def parse_step_dir(name):
    """``"0007"`` -> (7, None); ``"0007.failed-2"`` -> (7, 2); otherwise None."""
    m = _STEP_DIR_RX.match(name)
    if not m:
        return None
    return int(m.group(1)), (int(m.group(2)) if m.group(2) else None)


def _unknown(d, known, where=None):
    out = []
    for k in d:
        if k not in known:
            f = k if where is None else "%s.%s" % (where, k)
            out.append(_err(f, "unknown key"))
    return out


def _opt_str(d, k, field=None):
    v = d.get(k)
    if v is not None and not isinstance(v, str):
        return [_err(field or k, "must be a string or null")]
    return []


# --- status.md ------------------------------------------------------------

def validate_status(meta, body=""):
    if meta is None:
        return [_err(None, "status.md has no front matter")]
    out = _unknown(meta, STATUS_FIELDS)
    for k in STATUS_FIELDS:
        if k not in meta and k not in STATUS_OPTIONAL:
            out.append(_err(k, "missing"))
    if "wpk" in meta and meta["wpk"] != FORMAT_VERSION:
        out.append(_err("wpk", "must be the string %r, got %r" % (FORMAT_VERSION, meta.get("wpk"))))
    if "wpid" in meta and not is_wpid(meta["wpid"]):
        out.append(_err("wpid", "not a WPID: %r" % (meta["wpid"],)))
    if "project" in meta and not is_name(meta["project"]):
        out.append(_err("project", "not a valid name: %r" % (meta["project"],)))
    st = meta.get("state")
    if "state" in meta:
        if st in RESERVED_STATES:
            out.append(_err("state", "%s is reserved for %s" % (st, RESERVED_STATES[st])))
        elif st not in STATES:
            out.append(_err("state", "must be one of %s, got %r" % (", ".join(STATES), st)))
    for k in ("step", "attempts"):
        if k in meta and not (is_int(meta[k]) and meta[k] >= 0):
            out.append(_err(k, "must be an integer >= 0"))
    parent, key = meta.get("parent"), meta.get("spawn_key")
    if parent is not None and not is_wpid(parent):
        out.append(_err("parent", "must be a WPID or null"))
    if key is not None:
        parts = key.split(":") if isinstance(key, str) else []
        if (len(parts) != 3 or not is_wpid(parts[0]) or not parts[1].isdigit()
                or not parts[2].isdigit()):
            out.append(_err("spawn_key", "must be '<parent WPID>:<step>:<index>'"))
        elif parent is not None and parts[0] != parent:
            out.append(_err("spawn_key", "names %s but parent is %s" % (parts[0], parent)))
    if (parent is None) != (key is None):
        out.append(_err("spawn_key", "must be set exactly when parent is"))
    ch = meta.get("children")
    if "children" in meta:
        if not isinstance(ch, list) or not all(is_wpid(c) for c in ch):
            out.append(_err("children", "must be a list of WPIDs"))
        elif len(set(ch)) != len(ch):
            out.append(_err("children", "has duplicates"))
    seen = meta.get("children_seen")
    if "children_seen" in meta and not (isinstance(seen, dict) and all(
            is_wpid(k) and v in STATES for k, v in seen.items())):
        out.append(_err("children_seen", "must map child WPIDs to states"))
    on = meta.get("waiting_on")
    if "waiting_on" in meta and not (isinstance(on, list) and on and all(
            isinstance(t, str) and (is_wpid(t) or t.startswith(("request:", "job:"))) for t in on)):
        out.append(_err("waiting_on", "must be a non-empty list of child WPIDs and "
                        "request:<id> or job:<id>"))
    if ("waiting_on" in meta) != ("wait_mode" in meta):
        out.append(_err("wait_mode", "set exactly when waiting_on is"))
    elif "wait_mode" in meta and meta["wait_mode"] not in ("all", "any"):
        out.append(_err("wait_mode", "must be all or any"))
    out += _opt_str(meta, "resume_expr")
    wake = meta.get("wake_at")
    if wake is not None and not is_timestamp(wake):
        out.append(_err("wake_at", "must be a UTC timestamp like 2026-10-21T18:02:11Z"))
    if st == "SLEEPING" and wake is None:
        out.append(_err("wake_at", "required when SLEEPING"))
    if st in STATES and st != "SLEEPING" and wake is not None:
        out.append(_err("wake_at", "must be null unless SLEEPING"))
    if "model" in meta and not (isinstance(meta["model"], str) and meta["model"]):
        out.append(_err("model", "must be a non-empty string"))
    out += _opt_str(meta, "reason")
    if "next_size" in meta and not is_name(meta["next_size"]):
        out.append(_err("next_size", "must be a size name"))
    if "next_mem_mb" in meta and not (is_int(meta["next_mem_mb"]) and meta["next_mem_mb"] > 0):
        out.append(_err("next_mem_mb", "must be a whole number > 0"))
    if st in ("NEEDS_INPUT", "PAUSED", "FAILED") and not meta.get("reason"):
        out.append(_err("reason", "required when %s" % st))
    if "updated" in meta and not is_timestamp(meta["updated"]):
        out.append(_err("updated", "must be a UTC timestamp like 2026-10-21T18:02:11Z"))
    for k in ("stopped", "seen", "with_parent"):     # with_parent: upward.py
        if k in meta and not is_timestamp(meta[k]):
            out.append(_err(k, "must be a UTC timestamp like 2026-10-21T18:02:11Z"))
    if meta.get("stopped") and st not in ("COMPLETED", "PAUSED"):
        out.append(_err("stopped", "only when COMPLETED or PAUSED"))
    for k, ok in (("lifecycle", LIFECYCLES), ("autonomy", AUTONOMIES), ("review", REVIEWS)):
        if k in meta and meta[k] not in ok:
            out.append(_err(k, "must be one of %s" % ", ".join(ok)))
    if "owner" in meta and not (isinstance(meta["owner"], str) and meta["owner"]):
        out.append(_err("owner", "must be a non-empty string"))
    if list(k for k in meta if k in STATUS_FIELDS) != [k for k in STATUS_FIELDS if k in meta]:
        out.append(_warn(None, "keys are not in the spec order"))
    return out


# --- memento.md -----------------------------------------------------------

def _validate_glob(g):
    if not isinstance(g, str) or not g:
        return "must be a non-empty string"
    if g.startswith("/"):
        return "must be relative to state/"
    if ".." in g.replace("\\", "/").split("/"):
        return "must not contain '..'"
    return None


def _validate_upward(meta):
    """``review:`` and ``answer:``, what a parent decides for the owner (``upward.py``)."""
    out = []
    for k, must, more in (("review", ("packet", "verdict", "checked"), ("todo",)),
                          ("answer", ("packet", "id", "answer", "because"), ())):
        if k not in meta:
            continue
        v = meta[k]
        if not (isinstance(v, list) and v and all(isinstance(x, dict) for x in v)):
            out.append(_err(k, "must be a list of {%s}" % ", ".join(must + more)))
            continue
        for i, x in enumerate(v):
            at = "%s[%d]" % (k, i)
            out += _unknown(x, must + more, at)
            out += [_err("%s.%s" % (at, f), "required; text in quotes") for f in must
                    if not (isinstance(x.get(f), str) and x[f].strip())]
            if k == "review" and x.get("verdict") not in ("accept", "return"):
                out.append(_err(at + ".verdict", "must be accept or return"))
            elif x.get("verdict") == "return" and not (isinstance(x.get("todo"), str)
                                                       and x["todo"].strip()):
                out.append(_err(at + ".todo", "required with return: what is missing"))
        ids = [(x.get("packet"), x.get("id")) for x in v]
        if len({str(i) for i in ids}) != len(ids):
            out.append(_err(k, "names the same thing twice"))
    return out


def validate_spawn(spawn):
    if not isinstance(spawn, list):
        return [_err("spawn", "must be a list")]
    out = []
    names = set()
    for i, ent in enumerate(spawn):
        w = "spawn[%d]" % i
        if not isinstance(ent, dict):
            out.append(_err(w, "must be a mapping"))
            continue
        out += _unknown(ent, SPAWN_FIELDS, w)
        name = ent.get("name")
        if not is_name(name):
            out.append(_err(w + ".name", "required; must match [a-z0-9][a-z0-9_-]*"))
        elif name in names:
            out.append(_err(w + ".name", "duplicate name %r" % name))
        else:
            names.add(name)
        ins = ent.get("instruction")
        if not isinstance(ins, str) or not ins.strip():
            out.append(_err(w + ".instruction", "required; must be a non-empty string"))
        cp = ent.get("copy")
        if cp is not None:
            if not isinstance(cp, list):
                out.append(_err(w + ".copy", "must be a list of globs"))
            else:
                for j, g in enumerate(cp):
                    why = _validate_glob(g)
                    if why:
                        out.append(_err("%s.copy[%d]" % (w, j), why))
        out += _opt_str(ent, "model", w + ".model")
    return out


def memento_item(meta):
    """The plan item a step worked on, from its memento's optional ``item``, as
    a string (a list is joined with ", "), or None. Never an error: a missing
    or odd ``item`` only means the step's tokens are not charged to an item."""
    v = meta.get("item") if isinstance(meta, dict) else None
    if isinstance(v, (list, tuple)):
        v = ", ".join(str(x).strip() for x in v
                      if isinstance(x, (str, int, float)) and not isinstance(x, bool)
                      and str(x).strip())
    elif isinstance(v, (int, float)) and not isinstance(v, bool):
        v = str(v)
    if not isinstance(v, str):
        return None
    v = " ".join(v.split())
    return v[:ITEM_MAX] or None


def validate_memento(meta, body, proposal=True):
    """Check a memento.

    ``proposal=True`` is the model's ``.pending/memento.md``: front matter
    and ``resume`` are required. ``proposal=False`` is a committed memento:
    front matter may be absent or empty (a packet that has never run).
    """
    out = []
    if not meta:
        if proposal:
            return [_err(None, "memento has no front matter (resume: is required)")]
        if not body.strip():
            out.append(_err(None, "memento has no instruction"))
        return out
    for k, stage in MEMENTO_LATER.items():
        if k in meta:
            out.append(_err(k, "not supported yet: %s adds it" % stage))
    out += _unknown(meta, MEMENTO_FIELDS + tuple(MEMENTO_LATER))
    r = None
    if "resume" not in meta:
        out.append(_err("resume", "missing"))
    else:
        try:
            r = clock.parse_resume(meta["resume"])
        except clock.ResumeError as e:
            out.append(_err("resume", str(e)))
    out += _opt_str(meta, "reason")
    if r is not None and r.kind == "fail" and not meta.get("reason"):
        out.append(_err("reason", "required with resume: fail"))
    if "ask" in meta:
        from . import questions
        probs = questions.validate(meta["ask"])
        if probs:
            out += probs
        elif r is not None and r.kind in ("done", "fail"):
            out.append(_err("ask", "cannot go with resume: %s; the step after the answer "
                            "needs a resume" % r.kind))
        elif not body.strip():
            out.append(_err(None, "body is empty; with ask: it is the instruction for "
                            "after the answer"))
    if "spawn" in meta and meta["spawn"] is not None:
        out += validate_spawn(meta["spawn"])
    if "follow_ups" in meta:
        v = meta["follow_ups"]
        if not (isinstance(v, list) and len(v) <= 5 and all(
                isinstance(x, str) and x.strip() and len(x) <= 2000 for x in v)):
            out.append(_err("follow_ups", "a list of at most 5 short texts: work you found "
                            "that is not this task's"))
    if "send" in meta:
        v = meta["send"]
        if not (isinstance(v, list) and v and all(is_name(x) for x in v)
                and len(set(v)) == len(v)):
            out.append(_err("send", "a list of request ids, state/requests/<id>.md, for plan "
                            "items the owner approved"))
        elif "ask" in meta or (r is not None and r.kind in ("done", "fail")):
            out.append(_err("send", "cannot go with ask:, or with resume: done or fail"))
    out += _validate_upward(meta)
    if "rules" in meta:
        from . import rules
        out += [_err("rules", p) for p in rules.validate(meta["rules"])]
    if "size" in meta and not is_name(meta["size"]):
        out.append(_err("size", "must be the name of a job size, such as look"))
    if "compute" in meta:
        out += _validate_compute(meta["compute"])
    if r is not None and r.kind not in ("done", "fail") and not body.strip():
        out.append(_err(None, "body is empty; the next step needs an instruction"))
    return out


# --- TOML files -----------------------------------------------------------

def _validate_limits(d):
    out = []
    if "model" in d and not (isinstance(d["model"], str) and d["model"]):
        out.append(_err("model", "must be a non-empty string"))
    if "harness" in d:
        from .harness import names
        if d["harness"] not in names():
            out.append(_err("harness", "must be one of: %s" % ", ".join(names())))
    if "max_concurrent" in d and not (is_int(d["max_concurrent"]) and d["max_concurrent"] >= 1):
        out.append(_err("max_concurrent", "must be an integer >= 1"))
    if "max_attempts" in d and not (is_int(d["max_attempts"]) and d["max_attempts"] >= 1):
        out.append(_err("max_attempts", "must be an integer >= 1"))
    if "step_timeout" in d:
        try:
            parse_duration(d["step_timeout"])
        except ValueError as e:
            out.append(_err("step_timeout", str(e)))
    if "step_budget_usd" in d:
        v = d["step_budget_usd"]
        if not (isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0):
            out.append(_err("step_budget_usd", "must be a number > 0"))
    if "step_context_tokens" in d and not (is_int(d["step_context_tokens"])
                                           and d["step_context_tokens"] >= 0):
        out.append(_err("step_context_tokens", "must be an integer >= 0"))
    if "carry_session" in d and not isinstance(d["carry_session"], bool):
        out.append(_err("carry_session", "must be true or false"))
    if "carry_factor" in d:
        v = d["carry_factor"]
        if not (isinstance(v, (int, float)) and not isinstance(v, bool) and v > 1):
            out.append(_err("carry_factor", "must be a number > 1"))
    if "carry_ttl" in d:
        try:
            parse_duration(d["carry_ttl"])
        except ValueError as e:
            out.append(_err("carry_ttl", str(e)))
    for k in ("budget_usd_per_day", "budget_quota_per_week"):
        v = d.get(k, 0)
        if not (isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0):
            out.append(_err(k, "must be a number >= 0 (0: no cap)"))
    if "max_steps_per_hour" in d and not (is_int(d["max_steps_per_hour"])
                                          and d["max_steps_per_hour"] >= 0):
        out.append(_err("max_steps_per_hour", "must be a whole number >= 0 (0: no cap)"))
    return out


def _validate_profiles(d):
    from .profiles import validate
    t = d.get("profiles")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("profiles", "must be a table of [profiles.<name>] tables")]
    return [_err("profiles.%s" % name, msg) for name, pd in t.items()
            for msg in validate(name, pd)[:1]]


def _validate_server(d):
    t = d.get("server")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("server", "must be a table")]
    out = _unknown(t, tuple(SERVER_DEFAULTS), "server")
    port = t.get("port", 7878)
    if not (isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536):
        out.append(_err("server.port", "must be a port number"))
    for k in ("loopback", "tailnet", "run", "channel"):
        if k in t and not isinstance(t[k], bool):
            out.append(_err("server." + k, "must be true or false"))
    cport = t.get("channel_port", 0)
    if not (isinstance(cport, int) and not isinstance(cport, bool) and 0 <= cport < 65536):
        out.append(_err("server.channel_port", "must be a port number, or 0 for any"))
    if t.get("auth", "tailscale") not in SERVER_AUTH:
        out.append(_err("server.auth", "must be one of %s (token and pam are not built yet)"
                        % ", ".join(SERVER_AUTH)))
    elif t.get("auth") == "none" and t.get("tailnet"):
        out.append(_err("server.auth", "\"none\" cannot be used with tailnet = true"))
    elif t.get("auth") == "unix" and t.get("tailnet"):
        out.append(_err("server.auth", "\"unix\" is for listen = \"network\", not the tailnet"))
    for k in ("allow", "extra_hosts"):
        v = t.get(k, [])
        if not (isinstance(v, list) and all(isinstance(x, str) and x for x in v)):
            out.append(_err("server." + k, "must be a list of strings"))
    if t.get("listen", "") not in SERVER_LISTEN:
        out.append(_err("server.listen", "must be \"unix\", \"network\" or empty "
                        "(a TCP port on loopback)"))
    if t.get("tls", "off") not in SERVER_TLS:
        out.append(_err("server.tls", "must be one of %s" % ", ".join(SERVER_TLS)))
    for k in ("tls_cert", "tls_key"):
        if not isinstance(t.get(k, ""), str):
            out.append(_err("server." + k, "must be a path"))
    if t.get("tls") == "files" and not (t.get("tls_cert") and t.get("tls_key")):
        out.append(_err("server.tls", "\"files\" needs tls_cert and tls_key"))
    days = t.get("session_days", 30)
    if not (isinstance(days, int) and not isinstance(days, bool) and 0 < days <= 366):
        out.append(_err("server.session_days", "must be a number of days (1 to 366)"))
    if t.get("listen") == "network":
        if t.get("auth") != "unix":
            out.append(_err("server.listen", "\"network\" needs auth = \"unix\" "
                            "(docs/unix-login.md)"))
        if t.get("tls", "off") not in ("self-signed", "files"):
            out.append(_err("server.tls", "listen = \"network\" needs tls = \"self-signed\" "
                            "or \"files\": a session cookie must not cross the network "
                            "in clear"))
    return out


def _validate_ide(d):
    t = d.get("ide")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("ide", "must be a table")]
    out = _unknown(t, tuple(IDE_DEFAULTS), "ide")
    for k in ("desktop", "web", "workspace_trust", "sessions", "forward", "sessions_scribe",
              "hooks"):
        if k in t and not isinstance(t[k], bool):
            out.append(_err("ide." + k, "must be true or false"))
    for k in ("code", "ssh_host", "release"):
        if k in t and not isinstance(t[k], str):
            out.append(_err("ide." + k, "must be a string"))
    if t.get("desktop_link", "auto") not in ("auto", "remote", "local"):
        out.append(_err("ide.desktop_link", "must be auto, remote or local"))
    if t.get("backend", "server") not in IDE_BACKENDS:
        out.append(_err("ide.backend", "must be one of %s" % ", ".join(IDE_BACKENDS)))
    for k, dflt in (("idle_minutes", 60), ("max_servers", 8), ("sessions_poll_s", 5),
                    ("check_hours", 24),
                    ("sessions_keep_days", 30), ("scribe_idle_s", 1800), ("presence_ttl", 600),
                    ("idle_escalate", 900)):
        m = t.get(k, dflt)
        if not (isinstance(m, int) and not isinstance(m, bool) and m > 0):
            out.append(_err("ide." + k, "must be a positive whole number"))
    return out


def parse_mem(v):
    """``"32G"`` -> megabytes (32768). A bare number is megabytes. Raises ValueError."""
    m = _MEM_RX.match(v.strip().upper()) if isinstance(v, str) else None
    if is_int(v) and v >= 0:
        return v
    if not m:
        raise ValueError("expected a memory size like 512M, 4G or 1T, got %r" % (v,))
    n = int(m.group(1))
    return {"K": n // 1024, "": n, "M": n, "G": n * 1024, "T": n * 1024 * 1024}[m.group(2)]


def _strs(v):
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def validate_size(name, t, where="sched.sizes"):
    f = "%s.%s" % (where, name)
    if not is_name(name):
        return [_err(f, "a size name must match [a-z0-9][a-z0-9_-]*")]
    if not isinstance(t, dict):
        return [_err(f, "must be a table")]
    out = _unknown(t, SIZE_KEYS, f)
    if not (is_int(t.get("cpus")) and t["cpus"] >= 1):
        out.append(_err(f + ".cpus", "required; must be a whole number >= 1"))
    if "mem" in t:
        try:
            parse_mem(t["mem"])
        except ValueError as e:
            out.append(_err(f + ".mem", str(e)))
    if "time" in t:
        try:
            parse_duration(t["time"])
        except ValueError as e:
            out.append(_err(f + ".time", str(e)))
    for k in ("partition", "queue", "resources", "constraint", "env", "label", "description"):
        if k in t and not isinstance(t[k], str):
            out.append(_err("%s.%s" % (f, k), "must be a string"))
    if isinstance(t.get("resources"), str):
        try:
            lsf_sections(t["resources"])
        except ValueError as e:
            out.append(_err(f + ".resources", str(e)))
    if "extra" in t and not _strs(t["extra"]):
        out.append(_err(f + ".extra", "must be a list of strings"))
    return out


def _validate_budget(t):
    if not isinstance(t, dict):
        return [_err("sched.budget", "must be a table")]
    out = _unknown(t, tuple(SCHED_BUDGET_DEFAULTS), "sched.budget")
    if t.get("measure", "") not in ("", "usd", "tokens", "quota", "provider"):
        out.append(_err("sched.budget.measure", "must be usd, tokens, quota or provider"))
    for k in ("provider", "route"):
        if not isinstance(t.get(k, ""), str):
            out.append(_err("sched.budget." + k, "must be a string"))
    if t.get("measure") == "provider" and not t.get("provider"):
        out.append(_err("sched.budget.provider", "measure = \"provider\" needs provider = <name>"))
    if t.get("period", "week") not in ("day", "week", "month"):
        out.append(_err("sched.budget.period", "must be day, week or month"))
    for k in ("amount", "slack", "hard_cap", "default_step", "cache_read_weight"):
        v = t.get(k, 0)
        if not (isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0):
            out.append(_err("sched.budget." + k, "must be a number >= 0"))
    if "stale_after" in t:
        try:
            parse_duration(t["stale_after"])
        except ValueError as e:
            out.append(_err("sched.budget.stale_after", str(e)))
    if "tz" in t and t["tz"] and not is_zone(t["tz"]):
        out.append(_err("sched.budget.tz", "not a known IANA time zone"))
    sh = t.get("shape", {})
    if not isinstance(sh, dict):
        out.append(_err("sched.budget.shape", "must be a table"))
    else:
        out += _unknown(sh, ("weekday", "hour"), "sched.budget.shape")
        for k, n in (("weekday", 7), ("hour", 24)):
            v = sh.get(k)
            if v is not None and not (isinstance(v, list) and len(v) == n and all(
                    isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0
                    for x in v) and sum(v) > 0):
                out.append(_err("sched.budget.shape." + k,
                                "must be a list of %d numbers >= 0, not all 0" % n))
    return out


def _validate_compute(v):
    """A memento's ``compute:`` (docs/step-compute-plan.md P5)."""
    if not isinstance(v, dict):
        return [_err("compute", "must be a table such as {cpus: 8, mem: 16G, why: ...}")]
    out = _unknown(v, ("cpus", "mem", "why"), "compute")
    if not (is_int(v.get("cpus")) and v["cpus"] >= 1):
        out.append(_err("compute.cpus", "required; a whole number >= 1"))
    if "mem" in v:
        try:
            parse_mem(v["mem"])
        except (ValueError, TypeError, AttributeError) as e:
            out.append(_err("compute.mem", str(e)))
    if "why" in v and not (isinstance(v["why"], str) and len(v["why"]) <= 500):
        out.append(_err("compute.why", "must be a short text"))
    return out


def validate_sched(t):
    """``[sched]`` (docs/scheduler.md §10)."""
    if not isinstance(t, dict):
        return [_err("sched", "must be a table")]
    backend = t.get("backend", "local")
    known = SCHED_BACKENDS
    if backend not in SCHED_BACKENDS:
        from .sched import backends
        known = tuple(backends.names())
    # a plugin backend keeps its own settings in [sched.<name>]
    out = _unknown(t, tuple(SCHED_DEFAULTS) + (() if backend in SCHED_BACKENDS else (backend,)), "sched")
    if backend not in known:
        out.append(_err("sched.backend", "must be one of %s" % ", ".join(known)))
    for k in ("cores", "jobs", "step_cpus"):
        v = t.get(k, 0)
        if k == "jobs" and v == "auto":
            continue
        if not (is_int(v) and v >= 0):
            out.append(_err("sched." + k, "must be a whole number >= 0 (0: no limit)"))
    if t.get("mem", ""):
        try:
            parse_mem(t["mem"])
        except ValueError as e:
            out.append(_err("sched.mem", str(e)))
    for k in ("backfill_for", "age_after", "max_pending"):
        if k in t:
            try:
                parse_duration(t[k])
            except ValueError as e:
                out.append(_err("sched." + k, str(e)))
    if "unknown_grace" in t and t["unknown_grace"] not in ("0", 0):
        try:
            parse_duration(t["unknown_grace"])
        except ValueError as e:
            out.append(_err("sched.unknown_grace", str(e) + ' (or "0": none)'))
    if t.get("poll", ""):
        try:
            parse_duration(t["poll"])
        except ValueError as e:
            out.append(_err("sched.poll", str(e)))
    if t.get("tz") and not is_zone(t["tz"]):
        out.append(_err("sched.tz", "not a known IANA time zone"))
    if t.get("start_mode", "run") not in ("run", "drain"):
        out.append(_err("sched.start_mode", "must be run or drain"))
    if not isinstance(t.get("node_env", ""), str):
        out.append(_err("sched.node_env", "must be a string"))
    sizes = t.get("sizes", {})
    if not isinstance(sizes, dict):
        out.append(_err("sched.sizes", "must be a table of [sched.sizes.<name>] tables"))
        sizes = {}
    for name, st in sizes.items():
        out += validate_size(name, st)
    known = set(sizes) | set(SCHED_DEFAULTS["sizes"])
    for k in ("default_size", "spare_size"):
        v = t.get(k, SCHED_DEFAULTS[k])
        if v not in known:
            out.append(_err("sched." + k, "names no size in [sched.sizes]: %r" % (v,)))
    if "budget" in t:
        out += _validate_budget(t["budget"])
    for sub, keys in SCHED_BACKEND_KEYS.items():
        v = t.get(sub, {})
        if not isinstance(v, dict):
            out.append(_err("sched." + sub, "must be a table"))
            continue
        out += _unknown(v, keys, "sched." + sub)
        for k in keys:
            if k not in v:
                continue
            if k == "slot":
                if not isinstance(v[k], bool):
                    out.append(_err("sched.ide.slot", "must be true or false"))
            elif k == "transport":
                if v[k] not in IDE_TRANSPORTS:
                    out.append(_err("sched.ide.transport", "must be one of %s" % ", ".join(IDE_TRANSPORTS)))
            elif k == "extra":
                if not _strs(v[k]):
                    out.append(_err("sched.%s.extra" % sub, "must be a list of strings"))
            elif k in ("poll", "run_limit", "closed") and v[k]:
                try:
                    parse_duration(v[k])
                except ValueError as e:
                    out.append(_err("sched.%s.%s" % (sub, k), str(e)))
            elif not isinstance(v[k], str):
                out.append(_err("sched.%s.%s" % (sub, k), "must be a string"))
    return out


def _validate_console(d):
    t = d.get("console")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("console", "must be a table")]
    out = _unknown(t, tuple(CONSOLE_DEFAULTS), "console")
    if "model" in t and not (isinstance(t["model"], str) and t["model"].strip()):
        out.append(_err("console.model", "must be a model name"))
    v = t.get("budget_usd", 1.0)
    if not (isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0):
        out.append(_err("console.budget_usd", "must be a number > 0"))
    for k in ("max_running", "timeout_s", "max_actions"):
        m = t.get(k, 1)
        if not (isinstance(m, int) and not isinstance(m, bool) and m > 0):
            out.append(_err("console." + k, "must be a positive whole number"))
    return out


def _validate_desktop(d):
    t = d.get("desktop")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("desktop", "must be a table")]
    out = _unknown(t, tuple(DESKTOP_DEFAULTS), "desktop")
    if "enabled" in t and not isinstance(t["enabled"], bool):
        out.append(_err("desktop.enabled", "must be true or false"))
    if t.get("wm", "auto") not in DESKTOP_WMS:
        out.append(_err("desktop.wm", "must be one of %s" % ", ".join(DESKTOP_WMS)))
    if t.get("browser", "client") not in DESKTOP_BROWSERS:
        out.append(_err("desktop.browser", "must be one of %s" % ", ".join(DESKTOP_BROWSERS)))
    m = t.get("idle_min", 1)
    if not (isinstance(m, int) and not isinstance(m, bool) and m > 0):
        out.append(_err("desktop.idle_min", "must be a positive whole number"))
    if not re.fullmatch(r"\d{3,5}x\d{3,5}", str(t.get("geometry", "1600x1000"))):
        out.append(_err("desktop.geometry", "must be WIDTHxHEIGHT, e.g. 1600x1000"))
    if not isinstance(t.get("xvnc", ""), str):
        out.append(_err("desktop.xvnc", "must be a path or command name"))
    env = t.get("env", {})
    if not isinstance(env, dict) or not all(isinstance(v, (str, int, float)) and
                                            not isinstance(v, bool) for v in env.values()):
        out.append(_err("desktop.env", "must be a table of NAME = \"value\""))
    u = t.get("unset", [])
    if not (isinstance(u, list) and all(isinstance(x, str) for x in u)):
        out.append(_err("desktop.unset", "must be a list of variable names"))
    apps = t.get("apps", {})
    if not isinstance(apps, dict):
        out.append(_err("desktop.apps", "must be a table of name = \"command\" or "
                                        "{ cmd = \"...\", label = \"...\" }"))
    else:
        for k, v in apps.items():
            ok = isinstance(v, str) or (isinstance(v, dict) and isinstance(v.get("cmd", ""), str)
                                        and isinstance(v.get("label", ""), str)
                                        and set(v) <= {"cmd", "label"})
            if not ok:
                out.append(_err("desktop.apps." + k, "must be \"command\" or "
                                                     "{ cmd = \"...\", label = \"...\" }"))
    return out


def _validate_studio(d):
    t = d.get("studio")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("studio", "must be a table")]
    out = _unknown(t, tuple(STUDIO_DEFAULTS), "studio")
    if "chrome" in t and not isinstance(t["chrome"], str):
        out.append(_err("studio.chrome", "must be a path or command name"))
    for k in ("render_idle_minutes", "kernel_idle_minutes", "kernel_timeout_s"):
        m = t.get(k, 1)
        if not (isinstance(m, int) and not isinstance(m, bool) and m > 0):
            out.append(_err("studio." + k, "must be a positive whole number"))
    return out


HARNESS_KEYS = ("env", "env_file")     # [harnesses.<name>] (docs/harness.md)


def _validate_harness(d):
    t = d.get("harnesses")
    if t is None:
        return []
    if not (isinstance(t, dict) and all(isinstance(v, dict) for v in t.values())):
        return [_err("harnesses", "must be a table of [harnesses.<name>] tables")]
    out = []
    for name, h in t.items():
        k = "harnesses." + name
        out += _unknown(h, HARNESS_KEYS, k)
        env = h.get("env", {})
        if not (isinstance(env, dict) and all(isinstance(v, str) for v in env.values())):
            out.append(_err(k + ".env", "must be a table of strings"))
        if "env_file" in h and not (isinstance(h["env_file"], str) and h["env_file"]):
            out.append(_err(k + ".env_file", "must be a path"))
    return out


def _validate_plugins(d):
    """``[plugins]``: enable/disable lists of names; any other key is a
    plugin's own table, which only the plugin checks (design E1)."""
    t = d.get("plugins")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("plugins", "must be a table")]
    out = []
    for k, v in t.items():
        if k in ("enable", "disable"):
            if not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                out.append(_err("plugins." + k, "must be a list of plugin names"))
        elif not isinstance(v, dict):
            out.append(_err("plugins." + k, "must be a [plugins.%s] table" % k))
    return out


PRICE_KEYS = ("input", "output", "cache_write", "cache_write_1h", "cache_read")


def _validate_prices(d):
    """``[prices."<model glob>"]``: USD per million tokens for the sessions people
    drive (docs/session-cost-plan.md S3)."""
    t = d.get("prices")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("prices", 'must be a table of [prices."<model glob>"] tables')]
    out = []
    for glob, p in t.items():
        if not isinstance(p, dict):
            out.append(_err("prices." + glob, 'must be a [prices."%s"] table' % glob))
            continue
        for k, v in p.items():
            if k not in PRICE_KEYS:
                out.append(_err("prices.%s.%s" % (glob, k), "unknown key (one of %s)"
                                % ", ".join(PRICE_KEYS)))
            elif not (isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0):
                out.append(_err("prices.%s.%s" % (glob, k), "must be a number >= 0"))
        for k in ("input", "output"):
            if k not in p:
                out.append(_err("prices.%s.%s" % (glob, k), "is required"))
    return out


def _validate_site(d):
    """``[site]``: ``locked``, dotted keys of the site config a user's
    ``config.toml`` may not override (design E8.1)."""
    t = d.get("site")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("site", "must be a table")]
    out = _unknown(t, ("locked",), "site")
    v = t.get("locked", [])
    if not (isinstance(v, list) and all(isinstance(x, str) and x for x in v)):
        out.append(_err("site.locked", "must be a list of dotted keys"))
    return out


def _validate_plan(d):
    """``[plan]``: your planning (docs/collaboration.md §9.2)."""
    t = d.get("plan")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("plan", "must be a table")]
    out = _unknown(t, ("focus_wip", "review_wip"), "plan")
    for k in ("focus_wip", "review_wip"):
        v = t.get(k, 3)
        if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            out.append(_err("plan." + k, "must be a positive whole number"))
    return out


def _validate_notify(d):
    """``[notify]``: pushes and the digest (docs/collaboration.md §4.3; plan C6)."""
    t = d.get("notify")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("notify", "must be a table")]
    out = _unknown(t, ("ntfy_url", "ntfy_token", "link", "question_after_s", "max_per_hour",
                       "digest", "digest_at", "brief", "ready"), "notify")
    if not isinstance(t.get("ready", False), bool):
        out.append(_err("notify.ready", "must be true or false"))
    for k in ("ntfy_url", "link"):
        v = t.get(k, "")
        if not (isinstance(v, str) and (v == "" or v.startswith(("https://", "http://")))):
            out.append(_err("notify." + k, "must be an http(s) URL"))
    if not isinstance(t.get("ntfy_token", ""), str):
        out.append(_err("notify.ntfy_token", "must be a string"))
    for k in ("question_after_s", "max_per_hour"):
        v = t.get(k, 1)
        if not (isinstance(v, int) and not isinstance(v, bool) and v >= 0):
            out.append(_err("notify." + k, "must be a whole number >= 0"))
    if t.get("digest", "off") not in ("off", "hourly", "daily"):
        out.append(_err("notify.digest", "must be off, hourly or daily"))
    if "digest_at" in t and not (isinstance(t["digest_at"], str)
                                 and re.match(r"^\d{1,2}:\d{2}$", t["digest_at"])):
        out.append(_err("notify.digest_at", "must be HH:MM"))
    if not isinstance(t.get("brief", False), bool):
        out.append(_err("notify.brief", "must be true or false"))
    return out


def _validate_focus(d):
    """``[focus]``: the daily brief (docs/collaboration.md §9.4)."""
    t = d.get("focus")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("focus", "must be a table")]
    out = _unknown(t, ("time", "weekends", "off", "review", "review_day", "review_time",
                       "agent", "model", "budget_usd", "effort", "sessions"), "focus")
    if "model" in t and not (isinstance(t["model"], str) and t["model"].strip()):
        out.append(_err("focus.model", "must be a model name"))
    if "budget_usd" in t and (isinstance(t["budget_usd"], bool) or not isinstance(
            t["budget_usd"], (int, float)) or t["budget_usd"] <= 0):
        out.append(_err("focus.budget_usd", "must be a number above 0"))
    if "effort" in t and t["effort"] not in ("low", "medium", "high", "xhigh", "max"):
        out.append(_err("focus.effort", "must be low, medium, high, xhigh or max"))
    for k in ("time", "review_time"):
        if k in t and not (isinstance(t[k], str) and re.match(r"^\d{1,2}:\d{2}$", t[k])):
            out.append(_err("focus." + k, "must be HH:MM"))
    if "review_day" in t and not (isinstance(t["review_day"], str) and t["review_day"][:3].lower()
                                  in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")):
        out.append(_err("focus.review_day", "must be a day: mon, tue, ... sun"))
    for k in ("weekends", "off", "review", "agent", "sessions"):
        if k in t and not isinstance(t[k], bool):
            out.append(_err("focus." + k, "must be true or false"))
    return out


def _validate_home(d):
    """``[home]``: where the SQLite databases live and which host opens them
    (docs/it-bringup-plan.md Phase 3.2)."""
    t = d.get("home")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("home", "must be a table")]
    out = _unknown(t, ("state_dir", "state_host"), "home")
    for k in ("state_dir", "state_host"):
        if k in t and not (isinstance(t[k], str) and t[k]):
            out.append(_err("home." + k, "must be a non-empty string"))
    return out


def _validate_calendar(d):
    """``[calendar]``: a calendar feed for the brief and pushes (plan F3f)."""
    t = d.get("calendar")
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("calendar", "must be a table")]
    out = _unknown(t, ("ics",), "calendar")
    if "ics" in t and not isinstance(t["ics"], str):
        out.append(_err("calendar.ics", "must be a URL or a file path"))
    return out


def validate_config(d):
    out = _unknown(d, tuple(CONFIG_DEFAULTS) + ("profiles", "server", "ide", "sched", "forge",
                                                "console", "harnesses", "plugins", "site",
                                                "studio", "plan", "focus", "notify", "calendar",
                                                "desktop", "prices", "packets", "repo",
                                                "skills", "dispatch", "home")) \
        + _validate_home(d) + _validate_calendar(d) + _validate_limits(d) + _validate_profiles(d) \
        + _validate_server(d) + _validate_ide(d) \
        + _validate_plan(d) + _validate_focus(d) + _validate_notify(d) \
        + _validate_console(d) + _validate_studio(d) + _validate_desktop(d) \
        + _validate_forges(d.get("forge")) \
        + _validate_harness(d) \
        + _validate_plugins(d) + _validate_site(d) + _validate_prices(d) \
        + _validate_dispatch(d) + validate_repos(d.get("repo"))
    v = d.get("max_step_budget_usd", 1)
    if not (isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0):
        out.append(_err("max_step_budget_usd", "must be a number > 0"))
    if d.get("clone_tool", "ivpm") not in ("ivpm", "git"):
        out.append(_err("clone_tool", "must be ivpm or git"))
    if "sched" in d:
        out += validate_sched(d["sched"])
    return out


PACKET_LAYOUTS = ("board", "flat")
# checkin and the two after it: docs/sub-packets.md §3
DISPATCH_DEFAULTS = {"max_batch": 8, "steps": False, "max_depth": 2, "max_open": 8,
                     "checkin": "step", "checkin_budget_usd": 50, "max_checkins": 6}
CHECKINS = ("step", "note")


def _validate_dispatch(d):
    """``[packets]``, ``[skills]`` and ``[dispatch]`` (docs/agent-dispatch.md)."""
    out = []
    p = d.get("packets")
    if p is not None:
        if not isinstance(p, dict):
            out.append(_err("packets", "must be a table"))
        else:
            out += _unknown(p, ("root", "layout"), "packets")
            if "root" in p and not (isinstance(p["root"], str)):
                out.append(_err("packets.root", "must be a directory"))
            if p.get("layout", "board") not in PACKET_LAYOUTS:
                out.append(_err("packets.layout", "board (<root>/<board>/<name>) or flat "
                                "(<root>/<name>)"))
    sk = d.get("skills")
    if sk is not None:
        if not isinstance(sk, dict):
            out.append(_err("skills", "must be a table"))
        else:
            out += _unknown(sk, ("install",), "skills")
            if not isinstance(sk.get("install", True), bool):
                out.append(_err("skills.install", "must be true or false"))
    ds = d.get("dispatch")
    if ds is not None:
        if not isinstance(ds, dict):
            out.append(_err("dispatch", "must be a table"))
        else:
            out += _unknown(ds, tuple(DISPATCH_DEFAULTS), "dispatch")
            for k in ("max_batch", "max_depth", "max_open", "max_checkins"):
                if not (is_int(ds.get(k, 1)) and ds.get(k, 1) >= 1):
                    out.append(_err("dispatch." + k, "must be a whole number >= 1"))
            if not isinstance(ds.get("steps", False), bool):
                out.append(_err("dispatch.steps", "must be true or false"))
            if ds.get("checkin", "step") not in CHECKINS:
                out.append(_err("dispatch.checkin", "step or note"))
            v = ds.get("checkin_budget_usd", 0)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
                out.append(_err("dispatch.checkin_budget_usd", "must be a number >= 0 (0: no "
                                "limit)"))
    return out


REPO_KEYS = ("name", "url", "aliases", "upstream", "ref", "branch_prefix", "tool", "share",
             "notes")


def validate_repos(lst, where="repo"):
    """``[[repo]]``: repos the agent may name (docs/agent-dispatch.md §4.1), in
    config.toml and a board's .toml."""
    if lst is None:
        return []
    if not (isinstance(lst, list) and all(isinstance(e, dict) for e in lst)):
        return [_err(where, "must be a list of [[repo]] tables")]
    out, seen = [], set()
    for i, r in enumerate(lst):
        k = "%s[%d]" % (where, i)
        out += _unknown(r, REPO_KEYS, k)
        if not is_name(r.get("name")):
            out.append(_err(k + ".name", "required; must match [a-z0-9][a-z0-9_-]*"))
        elif r["name"] in seen:
            out.append(_err(k + ".name", "%s is named twice" % r["name"]))
        seen.add(r.get("name"))
        if not (isinstance(r.get("url"), str) and r["url"]):
            out.append(_err(k + ".url", "required; what to clone"))
        for x in ("upstream", "ref", "branch_prefix", "notes"):
            if x in r and not isinstance(r[x], str):
                out.append(_err(k + "." + x, "must be a string"))
        for x in ("aliases", "share"):
            if x in r and not (isinstance(r[x], list) and all(isinstance(y, str) and y
                                                               for y in r[x])):
                out.append(_err(k + "." + x, "must be a list of strings"))
        if r.get("tool", "ivpm") not in ("ivpm", "git"):
            out.append(_err(k + ".tool", "ivpm or git"))
    return out


FORGE_KEYS = (("name", "kind"), ("url", "token_env", "clone"))   # docs/starters-v1.md


def _validate_forges(lst):
    if lst is None:
        return []
    if not (isinstance(lst, list) and all(isinstance(e, dict) for e in lst)):
        return [_err("forge", "must be a list of [[forge]] tables")]
    out, seen = [], set()
    for i, f in enumerate(lst):
        k = "forge[%d]" % i
        out += _unknown(f, FORGE_KEYS[0] + FORGE_KEYS[1], k)
        if not is_name(f.get("name")):
            out.append(_err(k + ".name", "required; must match [a-z0-9][a-z0-9_-]*"))
        elif f["name"] in seen:
            out.append(_err(k + ".name", "%s is named twice" % f["name"]))
        seen.add(f.get("name"))
        if f.get("kind") not in ("github", "forgejo"):
            out.append(_err(k + ".kind", "must be github or forgejo"))
        elif f["kind"] == "forgejo" and not isinstance(f.get("url"), str):
            out.append(_err(k + ".url", "required for forgejo"))
        if f.get("clone", "https") not in ("https", "ssh"):
            out.append(_err(k + ".clone", "must be https or ssh"))
        for x in ("url", "token_env"):
            if x in f and not isinstance(f[x], str):
                out.append(_err(k + "." + x, "must be a string"))
    return out


def _validate_template(d):
    t = d.get("template")
    if t is not None and not (isinstance(t, str) and re.match(r"^[a-z0-9][a-z0-9_-]*@\d+$", t)):
        return [_err("template", "must look like 'blank@1'")]
    return []


SETUP_TABLES = {                        # docs/setup.md §4: (required, optional) keys
    "repo": (("name", "from"), ("branch", "share")),
    "input": (("from",), ("to",)),
    "link": (("from",), ("name",)),
    "smoke": (("run",), ("repo",)),
}


def _validate_setup(t):
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("setup", "must be a table")]
    out = _unknown(t, ("smoke_timeout",) + tuple(SETUP_TABLES), "setup")
    if "smoke_timeout" in t:
        try:
            parse_duration(t["smoke_timeout"])
        except ValueError as e:
            out.append(_err("setup.smoke_timeout", str(e)))
    for kind, (req, opt) in SETUP_TABLES.items():
        lst = t.get(kind, [])
        if not (isinstance(lst, list) and all(isinstance(e, dict) for e in lst)):
            out.append(_err("setup." + kind, "must be a list of [[setup.%s]] tables" % kind))
            continue
        for i, e in enumerate(lst):
            f = "setup.%s[%d]" % (kind, i)
            out += _unknown(e, req + opt, f)
            for k in req:
                if not (isinstance(e.get(k), str) and e[k]):
                    out.append(_err("%s.%s" % (f, k), "required; must be a non-empty string"))
            for k in opt:
                if k == "share":
                    v = e.get(k, [])
                    if not (isinstance(v, list) and all(isinstance(x, str) and x for x in v)):
                        out.append(_err(f + ".share", "must be a list of directory names"))
                elif k in e and not (isinstance(e[k], str) and e[k]):
                    out.append(_err("%s.%s" % (f, k), "must be a non-empty string"))
    return out


PROJECT_SCHED_KEYS = ("sizes", "weight", "max_cores",      # docs/scheduler.md §10
                      "job_hours", "job_cores")            # docs/long-jobs.md


def _validate_project_sched(d):
    out = []
    if "sizes" in d and not (isinstance(d["sizes"], list) and d["sizes"]
                             and all(is_name(x) for x in d["sizes"])):
        out.append(_err("sizes", "must be a non-empty list of size names"))
    if "weight" in d:
        v = d["weight"]
        if not (isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0):
            out.append(_err("weight", "must be a number > 0"))
    if "max_cores" in d and not (is_int(d["max_cores"]) and d["max_cores"] >= 0):
        out.append(_err("max_cores", "must be a whole number >= 0 (0: no limit)"))
    for k in ("job_hours", "job_cores"):
        v = d.get(k, 1)
        if isinstance(v, bool) or not isinstance(v, int if k == "job_cores" else (int, float)) or v <= 0:
            out.append(_err(k, "must be a number > 0"))
    return out


def _validate_docs(t):
    """``[docs]``: Sphinx docs on the board (docs/sphinx-docs-v1.md)."""
    if t is None:
        return []
    if not isinstance(t, dict):
        return [_err("docs", "must be a table")]
    out = _unknown(t, ("source", "python", "enabled", "auto"), "docs")
    src = t.get("source")
    if src is not None and not (isinstance(src, str) or (
            isinstance(src, list) and all(isinstance(x, str) for x in src))):
        out.append(_err("docs.source", "must be a path or a list of paths"))
    if "python" in t and not isinstance(t["python"], str):
        out.append(_err("docs.python", "must be a path"))
    for k in ("enabled", "auto"):
        if k in t and not isinstance(t[k], bool):
            out.append(_err("docs." + k, "must be true or false"))
    return out


def validate_project(d):
    known = ("name", "root", "created", "template", "tz", "model", "harness", "profile",
             "step_timeout", "max_attempts", "step_budget_usd", "step_context_tokens",
             "carry_session", "carry_ttl", "carry_factor", "permissions", "setup",
             "budget_usd_per_day", "budget_quota_per_week", "max_steps_per_hour",
             "origin", "pr", "docs", "deliver", "delivered", "checkin", "managed") + PROJECT_SCHED_KEYS
    out = _unknown(d, known) + _validate_setup(d.get("setup")) + _validate_project_sched(d)
    if "origin" in d and not (isinstance(d["origin"], dict) and all(
            isinstance(v, (str, int)) for v in d["origin"].values())):
        out.append(_err("origin", "must be a table of strings and numbers (docs/starters-v1.md)"))
    if d.get("checkin", "step") not in CHECKINS:
        out.append(_err("checkin", "step or note (docs/sub-packets.md §3)"))
    m = d.get("managed", False)
    if not isinstance(m, bool) and not (isinstance(m, str) and m.startswith("/")):
        out.append(_err("managed", "true, false or a folder's full path (docs/project-learning.md)"))
    if "pr" in d and not (isinstance(d["pr"], dict) and all(
            isinstance(v, (str, int)) for v in d["pr"].values())):
        out.append(_err("pr", "must be a table of strings and numbers (docs/starters-v1.md)"))
    if "delivered" in d and not (isinstance(d["delivered"], dict) and all(
            isinstance(v, (str, int)) for v in d["delivered"].values())):
        out.append(_err("delivered", "must be a table of strings and numbers"))
    dl = d.get("deliver")
    if dl is not None:                  # docs/agent-dispatch.md §5.4
        if not isinstance(dl, dict):
            out.append(_err("deliver", "must be a table"))
        else:
            out += _unknown(dl, ("do", "gate", "base"), "deliver")
            if dl.get("do") not in ("push", "draft-pr", "pr"):
                out.append(_err("deliver.do", "push, draft-pr or pr"))
            for k in ("gate", "base"):
                if k in dl and not (isinstance(dl[k], str) and dl[k].strip()):
                    out.append(_err("deliver." + k, "must be a non-empty string"))
    out += _validate_docs(d.get("docs"))
    if not is_name(d.get("name")):
        out.append(_err("name", "required; must match [a-z0-9][a-z0-9_-]*"))
    if not is_wpid(d.get("root")):
        out.append(_err("root", "required; must be a WPID"))
    if not is_timestamp(d.get("created")):
        out.append(_err("created", "required; must be a UTC timestamp"))
    out += _validate_template(d)
    if "tz" in d and not is_zone(d["tz"]):
        out.append(_err("tz", "not a known IANA time zone: %r" % (d["tz"],)))
    out += _validate_limits(d)
    if "profile" in d and not is_name(d["profile"]):
        out.append(_err("profile", "must be a profile name"))
    perm = d.get("permissions")
    if perm is not None:
        if not isinstance(perm, dict):
            out.append(_err("permissions", "must be a table"))
        else:
            out += _unknown(perm, tuple(PERMISSION_DEFAULTS) + ("dispatch",), "permissions")
            if not isinstance(perm.get("dispatch", False), bool):
                out.append(_err("permissions.dispatch", "must be true or false (its steps may "
                                "make packets: docs/agent-dispatch.md §5.5)"))
            at = perm.get("allowed_tools")
            if at is not None and not (isinstance(at, list) and all(isinstance(t, str) and t for t in at)):
                out.append(_err("permissions.allowed_tools", "must be a list of strings"))
            pm = perm.get("permission_mode")
            if pm is not None and pm not in PERMISSION_MODES:
                out.append(_err("permissions.permission_mode",
                                "must be one of %s" % ", ".join(PERMISSION_MODES)))
    return out


PACKET_SCHED_KEYS = ("priority", "size", "next")


def _validate_entry_sched(d):
    """The scheduling keys of a registry entry (docs/scheduler.md §3.2). Size
    names are checked against ``[sched.sizes]`` only as a warning (by the
    scheduler), so a config change never breaks an entry."""
    out = []
    if "priority" in d and d["priority"] not in SCHED_CLASSES:
        out.append(_err("priority", "must be one of %s" % ", ".join(SCHED_CLASSES)))
    if "size" in d and not is_name(d["size"]):
        out.append(_err("size", "must be a size name"))
    if d.get("sched", "run") not in ("run", "hold"):
        out.append(_err("sched", "must be run or hold"))
    if d.get("tree", "hold") not in ("hold", "frozen", "thaw"):       # ptree.py
        out.append(_err("tree", "must be hold, frozen or thaw"))
    for k in ("sched_by", "sched_at", "sched_reason", "tree_by", "tree_at", "tree_reason",
              "frozen"):
        out += _opt_str(d, k)
    pk = d.get("packets", {})
    if not isinstance(pk, dict):
        return out + [_err("packets", "must be a table of [packets.<wpid>] tables")]
    for w, t in pk.items():
        f = "packets.%s" % w
        if not is_wpid(w):
            out.append(_err(f, "not a WPID"))
        if not isinstance(t, dict):
            out.append(_err(f, "must be a table"))
            continue
        out += _unknown(t, PACKET_SCHED_KEYS, f)
        if "priority" in t and t["priority"] not in SCHED_CLASSES:
            out.append(_err(f + ".priority", "must be one of %s" % ", ".join(SCHED_CLASSES)))
        if "size" in t and not is_name(t["size"]):
            out.append(_err(f + ".size", "must be a size name"))
        if "next" in t and not isinstance(t["next"], bool):
            out.append(_err(f + ".next", "must be true or false"))
    return out


def validate_registry_entry(d, stem=None):
    out = _unknown(d, ("name", "path", "root", "created", "template", "board", "priority",
                       "size", "sched", "sched_by", "sched_at", "sched_reason", "packets",
                       "tree", "tree_by", "tree_at", "tree_reason", "frozen", "within"))
    out += _validate_entry_sched(d)
    if not is_name(d.get("name")):
        out.append(_err("name", "required; must match [a-z0-9][a-z0-9_-]*"))
    elif stem is not None and d["name"] != stem:
        out.append(_err("name", "is %r but the file is %s.toml" % (d["name"], stem)))
    if "board" in d and not is_name(d["board"]):
        out.append(_err("board", "must match [a-z0-9][a-z0-9_-]*"))
    p = d.get("path")
    if not (isinstance(p, str) and p.startswith("/")):
        out.append(_err("path", "required; must be an absolute path"))
    if not is_wpid(d.get("root")):
        out.append(_err("root", "required; must be a WPID"))
    if "within" in d and not is_wpid(d["within"]):
        out.append(_err("within", "must be the WPID of the packet it is kept in"))
    if not is_timestamp(d.get("created")):
        out.append(_err("created", "required; must be a UTC timestamp"))
    out += _validate_template(d)
    return out


def validate_board(d, stem=None):
    """``boards/<name>.toml`` (docs/boards.md)."""
    out = _unknown(d, ("name", "created", "title", "watch", "dir", "repo"))   # watch: validate_watches
    if not is_name(d.get("name")):
        out.append(_err("name", "required; must match [a-z0-9][a-z0-9_-]*"))
    elif stem is not None and d["name"] != stem:
        out.append(_err("name", "is %r but the file is %s.toml" % (d["name"], stem)))
    if not is_timestamp(d.get("created")):
        out.append(_err("created", "required; must be a UTC timestamp"))
    if "title" in d and not isinstance(d["title"], str):
        out.append(_err("title", "must be a string"))
    if "dir" in d and not (isinstance(d["dir"], str) and d["dir"]):
        out.append(_err("dir", "must be a directory: where this board's packets go"))
    return out + validate_repos(d.get("repo"))


WATCH_KEYS = ("name", "repos", "dir", "labels", "query", "every", "hold", "from", "model",
              "harness", "max_new", "enabled", "pr", "propose",   # docs/starters-v1.md, watchers
              "on", "branches", "workflows", "prompt", "since")    # docs/ci-watch.md
WATCH_REPO_RX = re.compile(r"^[a-z0-9][a-z0-9_-]*:[\w.-]+/(\*|[\w.-]+)$")   # owner/*: all


def validate_watches(lst):
    """``[[watch]]`` tables of a board."""
    if lst is None:
        return []
    if not (isinstance(lst, list) and all(isinstance(e, dict) for e in lst)):
        return [_err("watch", "must be a list of [[watch]] tables")]
    out, seen = [], set()
    for i, w in enumerate(lst):
        k = "watch[%d]" % i
        out += _unknown(w, WATCH_KEYS, k)
        if not is_name(w.get("name")):
            out.append(_err(k + ".name", "required; must match [a-z0-9][a-z0-9_-]*"))
        elif w["name"] in seen:
            out.append(_err(k + ".name", "%s is named twice" % w["name"]))
        seen.add(w.get("name"))
        r = w.get("repos")
        if not (isinstance(r, list) and r and all(isinstance(x, str) and WATCH_REPO_RX.match(x)
                                                   for x in r)):
            out.append(_err(k + ".repos", "required; a list of forge:owner/repo or "
                            "forge:owner/* (all the owner's repos)"))
        if "dir" in w and (not isinstance(w["dir"], str) or not w["dir"]):
            out.append(_err(k + ".dir", "where the packet folders go (leave it out for the "
                            "board's packet directory)"))
        for x in ("labels", "branches", "workflows"):
            if x in w and not (isinstance(w[x], list) and all(isinstance(y, str) and y
                                                               for y in w[x])):
                out.append(_err(k + "." + x, "must be a list of strings"))
        on = w.get("on", "issues")
        if on not in ("issues", "ci"):
            out.append(_err(k + ".on", "issues or ci (what the watcher makes packets for)"))
        for x in (("labels", "query") if on == "ci" else ("branches", "workflows", "since")):
            if x in w:
                out.append(_err(k + "." + x, "applies to on = %r watchers only" % (
                    "issues" if on == "ci" else "ci")))
        for x in ("query", "from", "model", "harness", "prompt"):
            if x in w and not isinstance(w[x], str):
                out.append(_err(k + "." + x, "must be a string"))
        for x in ("hold", "enabled", "propose"):
            if x in w and not isinstance(w[x], bool):
                out.append(_err(k + "." + x, "must be true or false"))
        if "pr" in w and w["pr"] not in ("off", "draft", "ready"):
            out.append(_err(k + ".pr", "off, draft or ready (open a pull request when a "
                            "packet completes)"))
        if "every" in w:
            try:
                if parse_duration(w["every"]) < 60:
                    out.append(_err(k + ".every", "at least 1m"))
            except ValueError as e:
                out.append(_err(k + ".every", str(e)))
        if "since" in w:
            try:
                parse_age(w["since"])
            except ValueError as e:
                out.append(_err(k + ".since", str(e)))
        if "max_new" in w and not (is_int(w["max_new"]) and w["max_new"] >= 1):
            out.append(_err(k + ".max_new", "must be an integer >= 1"))
    return out


# --- journal.jsonl --------------------------------------------------------

def validate_journal_record(rec):
    if not isinstance(rec, dict):
        return [_err(None, "record is not a JSON object")]
    t = rec.get("type")
    if t not in JOURNAL_TYPES:
        return [_err("type", "unknown record type %r" % (t,))]
    out = []
    if not is_timestamp(rec.get("t")):
        out.append(_err("t", "required; must be a UTC timestamp"))
    for k in JOURNAL_TYPES[t]:
        if k not in rec:
            out.append(_err(k, "missing in %s record" % t))
    for k in ("step", "attempt"):
        if k in rec and not (is_int(rec[k]) and rec[k] >= 0):
            out.append(_err(k, "must be an integer >= 0"))
    if t == "commit-begin" and "decision" in rec:
        dec = rec["decision"]
        if not isinstance(dec, dict):
            out.append(_err("decision", "must be an object"))
        else:
            for k in DECISION_FIELDS:
                if k not in dec:
                    out.append(_err("decision." + k, "missing"))
            if dec.get("state") is not None and dec.get("state") not in STATES:
                out.append(_err("decision.state", "not a state: %r" % (dec.get("state"),)))
            sp = dec.get("spawn")
            if sp is not None and not isinstance(sp, list):
                out.append(_err("decision.spawn", "must be a list"))
            elif sp:
                for i, ent in enumerate(sp):
                    w = "decision.spawn[%d]" % i
                    if not isinstance(ent, dict):
                        out.append(_err(w, "must be an object"))
                        continue
                    for k in DECISION_SPAWN_FIELDS:
                        if k not in ent:
                            out.append(_err("%s.%s" % (w, k), "missing"))
                    if "wpid" in ent and not is_wpid(ent["wpid"]):
                        out.append(_err(w + ".wpid", "not a WPID"))
    return out
