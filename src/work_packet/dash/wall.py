"""The watch wall's data (docs/watch-wall-plan.md): one tile per watched
project, showing its running packet (else its root): where it is in its
plan, what kind of activity is going on (the agent, its processes, waiting,
or quiet) and, once it has stopped, how it ended.

Built from the board's cards, so a poll of the wall costs one board build,
one ``/proc`` pass for every tile running here (at most every ``SCAN_S``),
and the incremental transcript parse of each tile.
"""

import os
import socket
import threading
import time
from datetime import datetime
from urllib.parse import quote

from .. import clock, frontmatter, layout, procs as procs_mod, questions, views
from ..packet import Packet
from . import data

AUTO_KEEP_S = 600       # an auto tile stays this long after its packet stopped
AGENT_S = 60            # a transcript event this recent: the agent is at work
QUIET_S = 300           # nothing from the agent or its processes this long: quiet
CPU_BUSY = 5.0          # percent of one CPU: the step's processes are at work
SCAN_S = 9              # seconds between /proc passes
RATE_N = 30             # minutes in a tile's sparkline
BAR_MAX = 48            # outline items in a tile's progress bar
FINISHED = ("COMPLETED", "FAILED")
SUBAGENT = ("Agent", "Task")   # a tool call that is the agent at work, in a sub-agent


def auto(cards, now):
    """The projects auto mode puts on the wall: running, asking you something,
    due to run again (a packet RUNNABLE or SLEEPING that is not being paused:
    between steps, waiting on a retry or a wake), or stopped less than
    ``AUTO_KEEP_S`` ago. (Finished work waiting for your review is not: Home
    lists it, and it would crowd out what is live.)"""
    out = []
    for c in cards:
        end = c.get("last_end")
        recent = end is not None and (now - end).total_seconds() < AUTO_KEEP_S
        asking = (c.get("root") or {}).get("state") == "NEEDS_INPUT"
        again = c.get("lifecycle", "open") == "open" and (c.get("pausable") or 0) > 0
        if c.get("running") or asking or again or recent:
            out.append(c["name"])
    return out


class Cpu:
    """CPU % of each running step's processes, from successive ``/proc`` passes.

    The step's root process (the model's CLI) is left out, so the figure is
    the work of the tools it started: a build or a simulation."""

    def __init__(self):
        self.lock = threading.Lock()
        self.at = 0.0
        self.keys = frozenset()
        self.got = {}           # key -> {"pct", "top"}
        self.prev = {}          # key -> (t, {pid: cpu_s})

    def sample(self, specs, now=None):
        """``specs``: key -> (root_pid, wpid, step). Returns key -> {"pct", "top"};
        ``pct`` None until a key has been seen twice."""
        now = time.time() if now is None else now
        with self.lock:
            if now - self.at < SCAN_S and set(specs) <= self.keys:
                return {k: self.got.get(k) for k in specs}
            seen = procs_mod.of_steps(specs, now) or {}
            got, prev = {}, {}
            for k, r in seen.items():
                root = specs[k][0]
                cpu = {p["pid"]: (p["cpu_s"], p["cmd"]) for p in r["procs"] if p["pid"] != root}
                prev[k] = (now, {pid: v[0] for pid, v in cpu.items()})
                pct, top = None, None
                last = self.prev.get(k)
                if last and now > last[0]:
                    dt = now - last[0]
                    use = {pid: max(v[0] - last[1].get(pid, 0.0), 0.0) / dt * 100
                           for pid, v in cpu.items()}
                    pct = sum(use.values())
                    if use:
                        pid = max(use, key=use.get)
                        if use[pid] >= 1:
                            top = {"cmd": cpu[pid][1], "pct": use[pid]}
                got[k] = {"pct": pct, "top": top, "count": len(cpu)}
            self.at, self.keys, self.got, self.prev = now, frozenset(specs), got, prev
            return {k: got.get(k) for k in specs}


def _bar(items):
    """The outline's states, at most ``BAR_MAX`` (a longer outline is sampled)."""
    states = [i["state"] for i in items]
    if len(states) <= BAR_MAX:
        return states
    step = len(states) / BAR_MAX
    return [states[int(i * step)] for i in range(BAR_MAX)]


def _rate(rate, now):
    m = int(now) // 60
    return [rate.get(k, 0) for k in range(m - RATE_N + 1, m + 1)]


def _since(ts, now):
    """Seconds from a transcript line's ISO ``timestamp`` to ``now``, or None."""
    try:
        return max(now - datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp(), 0.0)
    except (AttributeError, TypeError, ValueError):
        return None


def _base(c):
    root = c.get("root") or {}
    q = quote(c["name"])
    return {"name": c["name"], "board": c.get("board"), "url": "/p/%s" % q,
            "column": c.get("column"), "ball": (c.get("ball") or {}).get("text"),
            "cost_usd": c.get("spend_total") or 0.0, "state": root.get("state") or "?",
            "kind": "idle", "text": ""}


def prepare(c, e, now):
    """What a tile needs from its packet's files: ``(tile, spec)``; ``spec`` is
    ``(root_pid, wpid, step)`` when its step runs on this machine, for ``Cpu``."""
    t = _base(c)
    root, run = c.get("root") or {}, c.get("running")
    wpid = run["wpid"] if run else root.get("wpid")
    if not wpid or e is None:
        return t, None
    pkt = Packet(layout.run_dir(e["path"], wpid))
    try:
        meta, _ = pkt.load_status()
    except (OSError, frontmatter.FrontMatterError):
        meta = {}
    lz = data.running(pkt, clock.now())
    st = data.steps(pkt)
    cur = st[-1] if st else None
    tpath = os.path.join(pkt.steps_dir, cur["dir"], "transcript.jsonl") if cur else None
    feed = data.activity(tpath) if tpath else None
    try:
        last = os.path.getmtime(tpath) if tpath else None
    except OSError:
        last = None
    ol = data.outline(pkt)
    qs = questions.of_packet(pkt)
    ev = feed["events"][-1] if feed and feed["events"] else None
    t.update({
        "wpid": wpid, "short": wpid[:8],
        "packet": None if wpid == root.get("wpid") else (run or {}).get("name") or wpid[:8],
        "live": "/p/%s/%s/live" % (quote(c["name"]), wpid),
        "state": "RUNNING" if lz else meta.get("state") or "?",
        "step": (lz or {}).get("step") or meta.get("step"),
        "attempt": (lz or {}).get("attempt"),
        "since": lz["since"].timestamp() if lz and lz.get("since") else None,
        "host": (lz or {}).get("host"),
        "questions": len(qs),
        "ctx": feed["context"] if feed else None,
        "now": None if ev is None else ev["label"] if ev["kind"] == "text"
        else "%s: %s" % (ev["name"], ev["label"]),
        "last_event_age": now - last if last else None,
        "rate": _rate(feed.get("rate") or {}, now) if feed else [0] * RATE_N,
        "pending": (feed["pending"] or {}).get("name") if feed and lz else None,
        "pending_label": (feed["pending"] or {}).get("label") if feed and lz else None,
        "pending_s": _since((feed["pending"] or {}).get("at"), now) if feed and lz else None,
        "outline": None if ol is None else {
            "done": ol["done"], "total": ol["total"], "bar": _bar(ol["entries"]),
            "current": next((i["title"] for i in ol["entries"] if i.get("current")), None)},
    })
    wake = data._ts(meta.get("wake_at")) if not lz and meta.get("state") == "SLEEPING" else None
    if wake is not None:
        t["wake_at"] = wake.timestamp()
        t["wake"] = wake_text(wake, now, data._zone(e["path"]))
    if t["state"] in FINISHED or (not lz and meta.get("state") == "PAUSED" and root.get("stopped")):
        t["result"] = _result(c, meta, st, ol)
    spec = None
    if lz and lz.get("host") == socket.gethostname():
        try:
            pid = int((data._read(os.path.join(pkt.steps_dir, cur["dir"], "model.pid"))
                       or "").strip()) if cur else None
        except ValueError:
            pid = None
        spec = (pid, wpid, lz.get("step"))
    return t, spec


def wake_text(wake, now, tz):
    """``wakes 14:30 (in 2h 5m)``: a sleeping packet's scheduled resume, in the
    project's zone; the date too when it is not today."""
    loc = wake.astimezone(tz)
    today = datetime.fromtimestamp(now, tz).date()
    at = loc.strftime("%H:%M" if loc.date() == today else "%a %d %b %H:%M")
    left = wake.timestamp() - now
    return "wakes %s (%s)" % (at, "due" if left < 60 else views.relative(left))


def _result(c, meta, st, ol):
    """How a stopped packet ended, for its tile."""
    root = c.get("root") or {}
    last = next((s for s in reversed(st) if s["outcome"] == "committed"), None)
    ok = meta.get("state") == "COMPLETED"
    stopped = root.get("stopped") or root.get("updated")
    return {"ok": ok, "state": meta.get("state"),
            "why": None if ok else meta.get("reason") or root.get("reason"),
            "summary": (last or {}).get("summary") or root.get("summary") or "",
            "at": stopped.timestamp() if stopped else None,
            "wall_s": sum(s.get("duration_s") or 0 for s in st),
            "steps": len([s for s in st if s["outcome"] == "committed"]),
            "stopped_on": None if ol is None or ok else
            next((i["title"] for i in ol["entries"] if i.get("current")), None)}


def kind(t, cpu=None):
    """``t["kind"]`` and ``t["text"]``: who is at work (docs/watch-wall-plan.md
    "Activity kind"). ``cpu`` is the tile's ``Cpu.sample``, or None."""
    st, age = t["state"], t.get("last_event_age")
    pct = (cpu or {}).get("pct")
    t["cpu"] = pct
    t["top"] = (cpu or {}).get("top")
    if t.get("questions") or st == "NEEDS_INPUT":
        n = t.get("questions") or 0
        t["kind"], t["text"] = "waiting", "waiting on you" + (
            " · %d question%s" % (n, "s" if n != 1 else "") if n else "")
    elif st != "RUNNING":
        k = {"COMPLETED": "done", "FAILED": "failed", "RUNNABLE": "queued",
             "SLEEPING": "sleeping"}.get(st, "idle")
        t["kind"] = k
        t["text"] = t.get("wake") or t.get("ball") or st.lower()
    elif t.get("pending") in SUBAGENT:
        t["kind"] = "agent"
        t["text"] = "sub-agent" + (": %s" % t["pending_label"] if t.get("pending_label") else "")
    elif t.get("pending") and (pct is None or pct >= CPU_BUSY or (age or 0) < QUIET_S):
        t["kind"] = "process"
        where = " on %s" % t["host"] if t.get("remote") else ""
        t["text"] = "%s%s" % (t.get("pending_label") or t["pending"], where)
    elif age is not None and age < AGENT_S:
        t["kind"], t["text"] = "agent", t.get("now") or "working"
    elif pct is not None and pct >= CPU_BUSY:
        t["kind"] = "process"
        t["text"] = (t["top"] or {}).get("cmd") or "processes"
    elif age is not None and age < QUIET_S:
        t["kind"], t["text"] = "agent", "thinking"
    else:
        t["kind"], t["text"] = "quiet", "last: %s" % (t.get("now") or "nothing yet")
    return t


def tiles(cards, entries, names, now=None, cpu=None):
    """A tile for each of ``names`` that is a card; ``entries``: name -> registry entry;
    ``cpu``: a ``Cpu`` kept between polls."""
    now = time.time() if now is None else now
    by = {c["name"]: c for c in cards}
    out, specs = [], {}
    for n in names:
        c = by.get(n)
        if c is None:
            continue
        try:
            t, spec = prepare(c, entries.get(n), now)
        except (OSError, ValueError, KeyError) as ex:
            t, spec = _base(c), None
            t["error"] = str(ex)
        t["remote"] = t.get("host") is not None and t["host"] != socket.gethostname()
        if spec:
            specs[n] = spec
        out.append(t)
    got = cpu.sample(specs, now) if cpu is not None and specs else {}
    for t in out:
        kind(t, got.get(t["name"]))
    return out
