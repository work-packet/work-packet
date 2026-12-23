"""What a packet's step jobs had and used, and what its next one gets
(docs/step-compute-plan.md).

``sched/compute/<wpid>.json``, written by the dispatcher when a step's job ends:

- ``last``: what that job had (``cpus``, ``mem_mb``) and used (``cpu_s``,
  ``peak_mb``, ``cmd_s`` spent in commands, the ``longest`` one). The next
  step's prompt shows it.
- ``mem_mb``, ``calm``: memory raised after an out-of-memory kill, and how many
  steps in a row needed far less.
- ``idle``: steps in a row that asked for more CPUs and hardly used them.

Peak memory can include file cache, which the kernel gives back, so a peak at the
limit proves nothing: only the batch system's out-of-memory state raises memory.
"""

import dataclasses
import json
import os
import re

from .. import fsutil, schema
from . import config as sconfig

CALM_STEPS = 10         # this many calm steps in a row lower raised memory
IDLE_STEPS = 2          # this many idle steps in a row end a bigger size
IDLE_SHARE = 0.25       # idle: under this share of the CPUs busy while commands ran
IDLE_MIN_S = 60         # less time than this in commands says nothing
CMD_CHARS = 100
OOM = "out_of_memory"


def path(wpid, h=None):
    return os.path.join(sconfig.sched_dir(h), "compute", wpid + ".json")


def load(wpid, h=None):
    """The packet's record; {} if there is none."""
    try:
        with open(path(wpid, h), encoding="utf-8") as fp:
            d = json.load(fp)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(wpid, rec, h=None):
    p = path(wpid, h)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fsutil.atomic_write(p, json.dumps(rec, indent=1) + "\n")


def command_times(transcript):
    """``{"cmd_s", "longest": {"s", "cmd"}}``: the time a step's main thread spent
    waiting for commands, from its transcript; {} if that has no times. Calls that
    ran at once are not counted twice."""
    total, best, used, prev = 0.0, (0.0, ""), {}, None
    try:
        fp = open(transcript, encoding="utf-8", errors="replace")
    except OSError:
        return {}
    with fp:
        for line in fp:
            try:
                ev = json.loads(line)
                if ev.get("type") not in ("assistant", "user") or ev.get("parent_tool_use_id"):
                    continue
                t = _epoch(ev["timestamp"])
                blocks = (ev.get("message") or {}).get("content")
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            for b in blocks if isinstance(blocks, list) else ():
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use" and b.get("name") == "Bash":
                    used[b.get("id")] = (t, str((b.get("input") or {}).get("command") or ""))
                elif b.get("type") == "tool_result" and b.get("tool_use_id") in used:
                    t0, cmd = used.pop(b["tool_use_id"])
                    total += max(0.0, t - max(t0, prev or t0))
                    best = max(best, (t - t0, cmd))
            prev = t
    if prev is None:
        return {}
    out = {"cmd_s": round(total, 1)}
    if best[0] > 0:
        out["longest"] = {"s": round(best[0], 1), "cmd": _short(best[1])}
    return out


def _epoch(s):
    from datetime import datetime
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


# What a command line does before the command: `cd d;`, `export A=b &&`, `. env.sh;`
_SETUP = re.compile(r"\s*(?:(?:cd|export|source|\.|set|mkdir)\s[^;&|\n]*|\w+=[^\s;&|]*\s*)(?:;|&&|\n)\s*")


def _short(cmd):
    while True:
        m = _SETUP.match(cmd)
        if not m or not cmd[m.end():].strip():
            break
        cmd = cmd[m.end():]
    cmd = " ".join(cmd.replace("`", "'").split())
    return cmd if len(cmd) <= CMD_CHARS else cmd[:CMD_CHARS - 3] + "..."


def threads_busy(last):
    """CPUs busy on average while commands ran (all the job's time, if it is not
    known when they did), or None."""
    cpu, s = last.get("cpu_s"), last.get("cmd_s") or last.get("wall_s")
    if cpu is None or not s:
        return None
    return min(float(last.get("cpus") or cpu / s), cpu / s)


def ended(rec, job, cfg):
    """The record after a step's job. ``job``: ``step``, ``size``, ``cpus``,
    ``mem_mb``, ``wall_s``, ``cpu_s``, ``peak_mb``, ``oom`` and ``command_times``."""
    rec = dict(rec, last={k: v for k, v in job.items() if v is not None and v is not False})
    mem, cap = job.get("mem_mb") or 0, mem_cap(cfg)
    if job.get("oom") and mem:
        rec["mem_mb"], rec["calm"] = max(rec.get("mem_mb") or 0, mem, min(cap, 2 * mem)), 0
    elif rec.get("mem_mb"):
        lower, peak = rec["mem_mb"] // 2, job.get("peak_mb")
        rec["calm"] = (rec.get("calm") or 0) + 1 if peak is not None and peak < lower / 2 else 0
        if rec["calm"] >= CALM_STEPS:
            rec["mem_mb"], rec["calm"] = lower, 0
            if lower <= _default(cfg).mem_mb:
                del rec["mem_mb"], rec["calm"]
    busy, waited = threads_busy(job), job.get("cmd_s", job.get("wall_s")) or 0
    if (job.get("cpus") or 0) <= _default(cfg).cpus:
        rec["idle"] = 0                 # it went back to the default: it may ask again
    elif busy is not None and waited >= IDLE_MIN_S:
        rec["idle"] = (rec.get("idle") or 0) + 1 if busy < IDLE_SHARE * job["cpus"] else 0
    return rec


def _default(cfg):
    return sconfig.size(cfg, cfg["default_size"]) or sconfig.Size(cfg["default_size"], 1)


def mem_cap(cfg):
    """The most memory wpk gives a step by itself: the largest size's."""
    return max([z.mem_mb for z in sconfig.sizes(cfg).values()] or [0])


def is_idle(rec):
    return (rec.get("idle") or 0) >= IDLE_STEPS


def with_memory(size, cfg, rec, asked_mb=None):
    """``size`` with the memory the packet needs: what it asked for or what it was
    raised to, at most ``mem_cap``. Never less than the size has; a size that asks
    for none is left alone."""
    want = min(mem_cap(cfg), max(asked_mb or 0, rec.get("mem_mb") or 0))
    if not size.mem_mb or want <= size.mem_mb:
        return size
    return dataclasses.replace(size, mem_mb=want)


def pick(cfg, allowed, want):
    """(size name or None, memory in MB or None) for a memento's ``compute:``.
    None as the name leaves the packet its usual size: it has the CPUs. More CPUs
    than any allowed size gives the largest."""
    cpus = want["cpus"]
    mem = schema.parse_mem(want["mem"]) if want.get("mem") else None
    base = _default(cfg)
    if cpus <= base.cpus:
        return None, mem
    zs = [sconfig.size(cfg, n) for n in allowed]
    zs = [z for z in zs if z.cpus > base.cpus]
    if not zs:
        return None, mem

    def tied(z):                        # to a node or queue: only if nothing else has the CPUs
        return bool(z.constraint or z.extra or z.partition or z.queue)

    fit = [z for z in zs if z.cpus >= cpus]
    if fit:
        z = min(fit, key=lambda z: (z.cpus, tied(z)))       # min keeps config order
    else:
        z = min(zs, key=lambda z: (-z.cpus, tied(z)))
    return z.name, mem
