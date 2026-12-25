"""Schedules: a command, or a new task for the packet, every so often (docs/schedules.md).

``wpk schedule add collect --every "monday 05:41" -- python3 tools/collect.py``. The owner sets
it, and it belongs to the project: no memento carries it, and a failed run does not end it.

- ``<project>/schedules.toml``: the definitions. Edited while steps run, so not project.toml.
- ``<project>/schedules/<name>/state.json``: when it is due, the run in progress, the last run,
  and the news and failures you have not seen.
- ``<project>/schedules/<name>/runs.jsonl``: every run that ended.

``sync`` does the work, on each pass of the dispatcher and of ``wpk tick``. A command is a long
job (longjobs.py). A step is a hand-off to the root packet, which waits (``held``) until the
packet can take it. While a run is held or under way, what falls due is counted on it.

``items`` is what you are told: new output and failures, one item each per schedule. That a run
happened is not news.
"""

import glob
import json
import logging
import os
import re
import shlex
from datetime import timedelta

from . import clock, frontmatter, fsutil, layout, schema

log = logging.getLogger("wpk.schedules")

NOTIFY = ("quiet", "board", "push")
KEYS = ("name", "every", "command", "step", "cwd", "size", "time", "output", "notify", "paused",
        "by", "added")
TIME = "1h"                     # a command's limit
LATE_S = 600                    # later than this is said
OVERDUE_S = 900                 # nothing took it: is wpkd running?
TAIL, TAIL_CHARS = 40, 3000     # the end of the output, kept with the run
FILES_MAX, SHOW_FILES = 5000, 20
PAGE = 100                      # runs on the schedule's page
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,29}$")
CLOSED = ("done", "dropped")


class ScheduleError(Exception):
    pass


def _ts(t=None):
    return schema.format_timestamp(t or clock.now())


def _file(proj):
    return os.path.join(proj, "schedules.toml")


def _dir(proj, name):
    return os.path.join(proj, "schedules", name)


def _lock(proj):
    os.makedirs(os.path.join(proj, "schedules"), exist_ok=True)
    return fsutil.FileLock(os.path.join(proj, "schedules", ".lock"))


# --- definitions ----------------------------------------------------------------------------------

def check(d):
    """What is wrong with a definition: [message]."""
    out = []
    if not isinstance(d, dict):
        return ["a schedule must be a table"]
    if not isinstance(d.get("name"), str) or not _NAME.match(d["name"]):
        out.append("a schedule's name is lower-case letters, digits, - and _, 30 at most")
    out += ["unknown key %s" % k for k in d if k not in KEYS]
    try:
        clock.parse_every(d.get("every"))
    except clock.ResumeError as e:
        out.append(str(e))
    cmd, step = d.get("command"), d.get("step")
    if bool(cmd) == bool(step):
        out.append("a schedule runs a command (-- <command>) or a step (--step TEXT): one of them")
    if cmd and not (isinstance(cmd, list) and all(isinstance(c, str) for c in cmd)):
        out.append("command must be a list of strings")
    if step and (not isinstance(step, str) or not step.strip()):
        out.append("step must be text")
    for k in ("size", "time") if step else ():
        if d.get(k):
            out.append("%s is for commands; a step uses the project's (`wpk size`, `wpk set`)" % k)
    if d.get("time"):
        try:
            if schema.parse_duration(d["time"]) <= 0:
                raise ValueError("time must be more than nothing")
        except ValueError as e:
            out.append(str(e))
    if d.get("notify", "board") not in NOTIFY:
        out.append("notify must be one of %s" % ", ".join(NOTIFY))
    o = d.get("output", [])
    if not isinstance(o, list) or not all(isinstance(g, str) and g for g in o):
        out.append("output must be a list of file patterns")
    elif any(os.path.isabs(g) or ".." in g.split("/") for g in o):
        out.append("output patterns are relative to the folder it runs in, and stay inside it")
    return out


def load(proj):
    """The project's schedules, in the order they were added. Raises ScheduleError."""
    from .tomlio import load_toml
    try:
        ds = load_toml(_file(proj)).get("schedule") or []
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        raise ScheduleError("schedules.toml: %s" % e) from None
    seen = set()
    for d in ds if isinstance(ds, list) else [None]:
        bad = check(d)
        if not bad and d["name"] in seen:
            bad = ["there are two"]
        if bad:
            raise ScheduleError("schedules.toml: %s: %s" % (
                d.get("name", "?") if isinstance(d, dict) else "?", "; ".join(bad)))
        seen.add(d["name"])
    return ds


def _save(proj, ds):
    from .tomlio import save_toml
    save_toml(_file(proj), {"schedule": ds})


def get(proj, name):
    d = next((d for d in load(proj) if d["name"] == name), None)
    if d is None:
        raise ScheduleError("no schedule %s; `wpk schedule list` lists them" % name)
    return d


def add(proj, d, by=None, replace=False, h=None):
    """Add a schedule, or with ``replace`` change the one of that name. Returns it."""
    from . import longjobs
    from .packet import user
    d = {k: v for k, v in d.items() if v not in (None, "", [])}
    bad = check(d)
    if bad:
        raise ScheduleError("; ".join(bad))
    if d.get("command"):
        from .sched import config as sconfig
        cfg = sconfig.load(h)
        if d.get("size") and sconfig.size(cfg, d["size"]) is None:
            raise ScheduleError("no size %r; the sizes are %s" % (
                d["size"], ", ".join(sconfig.sizes(cfg))))
        hours = longjobs.caps(proj)[0]
        if schema.parse_duration(d.get("time", TIME)) > hours * 3600:
            raise ScheduleError("--time %s is too long: %g h at most (`wpk set job_hours=N`)" % (
                d["time"], hours))
    if not os.path.isdir(folder(proj, d)):
        raise ScheduleError("no folder %s" % folder(proj, d))
    with _lock(proj):
        ds = load(proj)
        at = next((i for i, x in enumerate(ds) if x["name"] == d["name"]), None)
        if at is not None and not replace:
            raise ScheduleError("there is a schedule %s already; --replace changes it" % d["name"])
        if at is None and replace:
            raise ScheduleError("no schedule %s to replace" % d["name"])
        d.update(by=by or user(), added=_ts())
        if at is None:
            ds.append(d)
        else:
            if ds[at].get("paused"):
                d["paused"] = True
            ds[at] = d
        _save(proj, ds)
        st = _state(proj, d["name"])
        _arm(proj, d, st, clock.now())
        _put(proj, d["name"], st)
    return d


def pause(proj, name, on=True):
    """Pause or resume. What fell due while paused is not caught up."""
    with _lock(proj):
        ds = load(proj)
        d = next((x for x in ds if x["name"] == name), None)
        if d is None:
            raise ScheduleError("no schedule %s" % name)
        if bool(d.get("paused")) == on:
            return False
        if on:
            d["paused"] = True
        else:
            d.pop("paused")
        _save(proj, ds)
        st = _state(proj, name)
        _disarm(st)
        if not on:
            _arm(proj, d, st, clock.now())
        _put(proj, name, st)
    return True


def remove(proj, name):
    """Remove a schedule. The record of its runs stays."""
    with _lock(proj):
        ds = load(proj)
        if not any(x["name"] == name for x in ds):
            raise ScheduleError("no schedule %s" % name)
        run = _state(proj, name).get("run")
        if run and run["state"] == "running":
            raise ScheduleError("run %d of %s is under way: wait for it, or cancel it first"
                                % (run["n"], name))
        _save(proj, [x for x in ds if x["name"] != name])
        st = _state(proj, name)         # the count goes on, if it is added again
        _put(proj, name, {"n": st.get("n", 0)})


def ask(proj, name, by=None):
    """``wpk schedule run``: run it now. The next pass starts it."""
    from .packet import user
    with _lock(proj):
        get(proj, name)
        if _closed(_root(proj)[1]):
            raise ScheduleError("the project is done, so its schedules have stopped; reopen it first")
        st = _state(proj, name)
        run = st.get("run")
        if run and run["state"] == "running":
            raise ScheduleError("run %d is under way, and runs never overlap" % run["n"])
        st["asked"] = {"by": by or user(), "t": _ts()}
        _put(proj, name, st)


def folder(proj, d):
    """Where it runs: ``cwd``, from the project's folder."""
    from . import jobs
    return os.path.normpath(os.path.join(jobs.folder(proj), d.get("cwd") or "."))


def command(d):
    c = d["command"]
    return c[0] if len(c) == 1 else " ".join(shlex.quote(x) for x in c)


# --- state ----------------------------------------------------------------------------------------

def _state(proj, name):
    try:
        with open(os.path.join(_dir(proj, name), "state.json"), encoding="utf-8") as fp:
            st = json.load(fp)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def _put(proj, name, st):
    os.makedirs(_dir(proj, name), exist_ok=True)
    fsutil.atomic_write(os.path.join(_dir(proj, name), "state.json"),
                        json.dumps(st, indent=1, sort_keys=True) + "\n")


def _tz(proj):
    from .project import ProjectError, load_project
    try:
        return load_project(proj).get("tz")
    except (OSError, ValueError, ProjectError):
        return None


def _zone(name):
    try:
        return clock.zone(name)
    except clock.ResumeError:
        return clock.zone(None)


def _arm(proj, d, st, now):
    """Set the next due time, unless it stands for this recurrence and zone already."""
    tz = _tz(proj)
    if st.get("next") and (st.get("every"), st.get("tz")) == (d["every"], tz):
        return
    st.update(every=d["every"], tz=tz, next=_ts(clock.next_due(d["every"], now, _zone(tz))))


def _disarm(st):
    st.pop("next", None)
    st.pop("asked", None)
    if (st.get("run") or {}).get("state") == "held":
        st.pop("run")


def _root(proj):
    """(the root packet, its status meta)."""
    from .packet import Packet
    from .project import load_project
    pkt = Packet(layout.run_dir(proj, load_project(proj)["root"]))
    return pkt, pkt.load_status()[0]


def _closed(meta):
    """Someone marked the project done or dropped it. A packet that merely finished has not."""
    return meta.get("lifecycle") in CLOSED


# --- the pass -------------------------------------------------------------------------------------

def sync(h=None, entries=None):
    """Watch the runs under way, and start what is due. Returns [(project, message)]."""
    from . import registry
    out = []
    for e in registry.entries(h) if entries is None else entries:
        if not os.path.exists(_file(e["path"])):
            continue
        try:
            with _lock(e["path"]):
                for d in load(e["path"]):
                    try:
                        out += [(e["name"], "schedule %s: %s" % (d["name"], m))
                                for m in _one(e, d, h)]
                    except Exception:           # noqa: BLE001 - one never stops the others
                        log.exception("schedule %s of %s", d["name"], e["name"])
        except (ScheduleError, OSError) as ex:
            log.warning("schedules of %s: %s", e["name"], ex)
    return out


def _one(e, d, h):
    proj, name, now = e["path"], d["name"], clock.now()
    st = _state(proj, name)
    was, said = json.dumps(st, sort_keys=True), []
    pkt, meta = _root(proj)
    run = st.get("run")
    if run and run["state"] == "running":
        end = (_watch_command if run["kind"] == "command" else _watch_step)(pkt, meta, d, run)
        if end:
            _ended(proj, d, st, run, pkt, **end)
            said.append("run %d %s" % (run["n"], run["state"]))
    if d.get("paused") or _closed(meta):
        _disarm(st)
    else:
        _arm(proj, d, st, now)
        run, asked = st.get("run"), st.pop("asked", None)
        due = schema.parse_timestamp(st["next"])
        if due <= now:
            tz, missed, t = _zone(st["tz"]), 0, due
            while missed < 1000:
                t = clock.next_due(d["every"], t, tz, anchor=due)
                if t > now:
                    break
                missed += 1
            st["next"] = _ts(t if t > now else clock.next_due(d["every"], now, tz))
            if run:
                run["skipped"] = run.get("skipped", 0) + 1 + missed
            else:
                run = _new(st, d, due, now, missed=missed)
        if asked:
            if not run:
                run = _new(st, d, now, now, asked=asked["by"])
            elif run["state"] == "held":
                run["asked"] = asked["by"]
        if run and run["state"] == "held":
            _put(proj, name, st)            # a crash from here finds the run it was starting
            bad = _start(proj, d, st, run, pkt, meta, h)
            if bad:
                _ended(proj, d, st, run, pkt, "failed", why=bad)
                said.append("run %d could not start: %s" % (run["n"], bad))
            elif run["state"] == "running":
                said.append("run %d started" % run["n"])
    if json.dumps(st, sort_keys=True) != was:
        _put(proj, name, st)
    return said


def _new(st, d, due, now, missed=0, asked=None):
    st["n"] = st.get("n", 0) + 1
    run = {"n": st["n"], "kind": "command" if d.get("command") else "step", "state": "held",
           "due": _ts(due), "late_s": int((now - due).total_seconds())}
    if missed:
        run["missed"] = missed
    if asked:
        run["asked"] = asked
    st["run"] = run
    return run


def _tag(d):
    return "schedule:%s" % d["name"]


def _start(proj, d, st, run, pkt, meta, h):
    """Start a held run if it can start now; else ``run["why"]`` says what it waits for.
    Returns why it never will, or None."""
    from . import longjobs
    if run["kind"] == "command":
        tag = {"name": d["name"], "n": run["n"]}
        r = next((r for r in longjobs.of_packet(pkt) if r.get("schedule") == tag), None)
        if r is None:
            _before(proj, d)
            env = dict(os.environ, WPK_SCHEDULE=d["name"], WPK_SCHEDULE_DUE=run["due"],
                       WPK_PROJECT_DIR=proj)
            env.pop("WPK_STEP", None)
            try:
                r = longjobs.submit(pkt, d["command"], schema.parse_duration(d.get("time", TIME)),
                                    "sched-" + d["name"], d.get("size"), cwd=folder(proj, d),
                                    by=_tag(d), h=h, env=env, schedule=tag)
            except (longjobs.LongJobError, ValueError, OSError) as ex:
                return str(ex)
        run.update(state="running", start=_ts(), job=r["id"])
        run.pop("why", None)
        return None
    from . import actions, executor
    records = pkt.journal().records
    mark = _mark(d, run)
    if not any(r.get("type") == "handoff" and r.get("by") == _tag(d) and
               (r.get("instruction") or "").startswith(mark) for r in records):
        run["why"] = _busy(pkt, meta, st, run, records)
        if run["why"]:
            return None
        _before(proj, d)
        out = actions.continue_(pkt, _instruction(d, st, run), by=_tag(d),
                                defer=not run.get("asked"))
        if out.code != executor.OK:         # someone else has it now: the next pass tries again
            run["why"] = out.msg
            return None
        records = pkt.journal().records
    run.update(state="running", start=_ts(), batch=executor.batch_of(records))
    run.pop("why", None)
    return None


def _busy(pkt, meta, st, run, records):
    """Why the packet can't take a new task now, or None (docs/triggers.md §3.1)."""
    from . import executor
    s, asked = meta.get("state"), run.get("asked")
    if executor._leased(pkt) or s in ("RUNNABLE", "SLEEPING"):
        return "the packet is busy with other work"
    if meta.get("taken_by"):
        return "%s has the packet in the studio" % meta["taken_by"]
    if s == "NEEDS_INPUT":
        return "the packet is waiting for your answer"
    if s == "FAILED" and not asked:
        last = st.get("last") or {}
        if last.get("batch") != executor.batch_of(records):
            return "the packet failed at other work"
    if s == "PAUSED" and not asked:
        return "the packet has not been started" if meta.get("reason") == schema.REASON_SETUP \
            else "the packet is paused"
    if meta.get("autonomy") == "manual" and not asked:
        return "the packet is yours alone (autonomy manual)"
    return None


def _mark(d, run):
    return "[schedule %s · run %d · " % (d["name"], run["n"])


def _instruction(d, st, run):
    tz = _zone(st.get("tz"))
    due = schema.parse_timestamp(run["due"]).astimezone(tz).strftime("%Y-%m-%d %H:%M %Z")
    late = int((clock.now() - schema.parse_timestamp(run["due"])).total_seconds())
    when = "asked for by %s" % run["asked"] if run.get("asked") else "due %s%s" % (
        due, ", %s late" % _span(late) if late > LATE_S else "")
    missed = run.get("missed", 0) + run.get("skipped", 0)
    if missed:
        when += "; %d other due time%s passed without a run" % (missed, "" if missed == 1 else "s")
    return "%s%s]\n\n%s\n\nThe schedule starts the next run by itself. When this one is finished, end " \
        "with `resume: done`; do not set a timer for the next." % (_mark(d, run), when, d["step"].strip())


# --- the end of a run -----------------------------------------------------------------------------

def _watch_command(pkt, meta, d, run):
    from . import longjobs
    r = longjobs.find(pkt, run["job"])
    if r is None:
        return {"state": "failed", "why": "its job record is gone"}
    if r.get("host"):
        run["host"] = r["host"]
    if r["state"] != longjobs.ENDED:
        if r.get("why"):
            run["why"] = r["why"]
        else:
            run.pop("why", None)
        return None
    run.pop("why", None)
    if r.get("started"):
        run["start"] = r["started"]
    ok = r["how"] == "exited" and r["code"] == 0
    why = None if ok else "exit %s" % r["code"] if r["how"] == "exited" else longjobs.state_text(r)
    last = longjobs.tail(r, 1).strip()
    if why and last and r["how"] != "cancelled":
        why += ": %s" % last[:200]
    return {"state": "ok" if ok else "cancelled" if r["how"] == "cancelled" else "failed",
            "why": why, "exit": r.get("code"),
            "end": r.get("ended"), "said": [s["text"] for s in longjobs.signals(r)],
            "tail": longjobs.tail(r, TAIL)[-TAIL_CHARS:]}


def _watch_step(pkt, meta, d, run):
    from . import executor, report
    s = meta.get("state")
    if executor.batch_of(pkt.journal().records) != run["batch"]:
        return {"state": "ok", "why": "the packet was given other work", "text": ""}
    if s == "COMPLETED":
        rep = report.of_packet(pkt)
        text = " ".join(str(rep[0].get("outcome") or "").split()) if rep else ""
        if not text:
            text = next((ln.strip() for ln in pkt.load_status()[1].splitlines() if ln.strip()), "")
        return {"state": "ok", "text": text or "finished", "end": meta.get("stopped")}
    if s == "FAILED":
        return {"state": "failed", "why": meta.get("reason") or "failed"}
    if _closed(meta):
        return {"state": "cancelled", "why": "the project was marked %s" % meta["lifecycle"]}
    if s == "NEEDS_INPUT":
        run["why"] = "it asks you something"
    elif s == "PAUSED":
        run["why"] = "the packet is paused"
    else:
        run.pop("why", None)
    return None


def _scan(proj, d):
    """{file, relative to the folder it runs in: [mtime, size]} for its output patterns."""
    top, out = folder(proj, d), {}
    for g in d.get("output") or ():
        for p in glob.iglob(os.path.join(glob.escape(top), g), recursive=True):
            try:
                s = os.stat(p)
            except OSError:
                continue
            if os.path.isfile(p):
                out[os.path.relpath(p, top)] = [s.st_mtime_ns, s.st_size]
            if len(out) >= FILES_MAX:
                return out
    return out


def _before(proj, d):
    if d.get("output"):
        os.makedirs(_dir(proj, d["name"]), exist_ok=True)
        fsutil.atomic_write(os.path.join(_dir(proj, d["name"]), "before.json"),
                            json.dumps(_scan(proj, d)) + "\n")


def _changed(proj, d):
    """The output files that are new or changed since the run started, newest first."""
    if not d.get("output"):
        return []
    try:
        with open(os.path.join(_dir(proj, d["name"]), "before.json"), encoding="utf-8") as fp:
            old = json.load(fp)
    except (OSError, ValueError):
        return []                       # the patterns were set while it ran: nothing to compare with
    new = _scan(proj, d)
    return sorted((f for f in new if new[f] != old.get(f)), key=lambda f: new[f], reverse=True)


def _ended(proj, d, st, run, pkt, state, why=None, end=None, said=(), text=None, tail="", **kw):
    """Record a run's end, and what it is worth telling."""
    files = _changed(proj, d) if run.get("start") else []
    said = [s for s in said if s]
    run.update(kw, state=state, end=end or _ts())
    run.pop("why", None)
    if why:
        run["why"] = why
    if said:
        run["said"] = said[-20:]
    if files:
        run["files"], run["n_files"] = files[:SHOW_FILES], len(files)
    news = state == "ok" and bool(files or said or (text and not d.get("output")))
    head = (said[-1] if said else text if text else "") if news else ""
    if files and news:
        what = "%d new or changed file%s: %s" % (len(files), "" if len(files) == 1 else "s", ", ".join(
            files[:3]) + (", …" if len(files) > 3 else ""))
        head = "%s (%s)" % (head, what) if head else what
    run["text"] = head or why or text or ("nothing new" if d.get("output") else "")
    if news:
        run["news"] = True
    os.makedirs(_dir(proj, d["name"]), exist_ok=True)
    fsutil.append_line(os.path.join(_dir(proj, d["name"]), "runs.jsonl"),
                       json.dumps(dict(run, tail=tail) if tail else run, sort_keys=True))
    st["last"] = run
    st.pop("run", None)
    if state == "failed":
        f = st.get("fail") or {"since": run["end"], "runs": 0}
        st["fail"] = dict(f, runs=f["runs"] + 1, text=run["text"])
    elif state == "ok":
        st.pop("fail", None)            # it works again: nothing for you to do
    if news and d.get("notify") != "quiet":
        st["news"] = {"since": run["end"], "runs": (st.get("news") or {}).get("runs", 0) + 1,
                      "text": run["text"]}
    if run["kind"] == "step" and state == "ok":
        from . import executor          # its output is told here, not as "review it" too
        executor.mark_seen(pkt, by=_tag(d))


# --- telling --------------------------------------------------------------------------------------

def items(proj):
    """Attention items (the shape of ``jobs.items``): per schedule, its new output and its
    failures you have not seen. ``since`` is the newest output's, so more output is news again,
    and the first failure's, so a run of them is told once."""
    out = []
    try:
        ds = load(proj)
    except ScheduleError as e:
        return [{"type": "schedule", "source": "schedules.toml", "since": 0, "failed": True,
                 "text": str(e), "schedule": None, "push": False}]
    for d in ds:
        st = _state(proj, d["name"])
        for k in ("fail", "news"):
            n = st.get(k)
            if not n:
                continue
            if k == "fail" and (st.get("last") or {}).get("batch") and d.get("notify") != "push":
                continue                # the packet itself is FAILED, and says so
            many = n["runs"] > 1
            text = ("%s failed%s: %s" % (d["name"], " %d times" % n["runs"] if many else "", n["text"])
                    if k == "fail" else "%s: %s%s" % (d["name"], "%d runs with new output; the last: "
                                                      % n["runs"] if many else "", n["text"]))
            out.append({"type": "schedule", "source": "%s:%s" % (d["name"], k), "text": text,
                        "since": schema.parse_timestamp(n["since"]).timestamp(), "failed": k == "fail",
                        "schedule": d["name"], "push": d.get("notify") == "push"})
    return out


def mark_seen(proj, name):
    """You opened its page."""
    st = _state(proj, name)
    if not (st.get("news") or st.get("fail")):
        return False
    with _lock(proj):
        st = _state(proj, name)
        st.pop("news", None)
        st.pop("fail", None)
        _put(proj, name, st)
    return True


def runs(proj, name, limit=PAGE):
    """Its ended runs, newest first."""
    try:
        with open(os.path.join(_dir(proj, name), "runs.jsonl"), "rb") as fp:
            fp.seek(0, 2)
            size = fp.tell()
            fp.seek(max(0, size - limit * 8192))
            lines = fp.read().decode("utf-8", "replace").splitlines()[1 if size > limit * 8192 else 0:]
    except OSError:
        return []
    out = []
    for ln in reversed(lines[-limit:]):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def file_of(proj, d, rel):
    """The path of an output file, if some run recorded it; else None."""
    if not any(rel in (r.get("files") or ()) for r in runs(proj, d["name"])):
        return None
    top = os.path.realpath(folder(proj, d))
    p = os.path.realpath(os.path.join(top, rel))
    return p if p.startswith(top + os.sep) and os.path.isfile(p) else None


def next_due(proj):
    """When this project's schedules next need a pass, or None."""
    if not os.path.exists(_file(proj)):
        return None
    try:
        ts = [_state(proj, d["name"]).get("next") for d in load(proj) if not d.get("paused")]
    except ScheduleError:
        return None
    return min((schema.parse_timestamp(t) for t in ts if t), default=None)


def _span(secs):
    secs = int(secs)
    for n, u in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if secs >= n:
            return "%d %s%s" % (secs // n, u, "" if secs // n == 1 else "s")
    return "%d seconds" % secs


def local(ts, tz):
    return schema.parse_timestamp(ts).astimezone(tz).strftime("%a %Y-%m-%d %H:%M") if ts else ""


def run_text(run, tz):
    """``ok Mon 2026-12-28 05:41: 1 new or changed file: ...``."""
    word = {"ok": "ok", "failed": "FAILED", "cancelled": "cancelled", "running": "running",
            "held": "waiting"}[run["state"]]
    t = "%s %s" % (word, local(run.get("start") or run.get("end") or run["due"], tz))
    note = run.get("text") or run.get("why")
    return t + (": %s" % note if note else "")


def rows(proj, meta=None, now=None):
    """Each schedule as a person reads it: its definition, and ``status`` (scheduled, running,
    held, paused, stopped, overdue), ``next_t``, ``next``, ``last``, ``now``, ``what``."""
    ds = load(proj)
    if not ds:
        return []
    now = now or clock.now()
    if meta is None:
        try:
            meta = _root(proj)[1]
        except (OSError, frontmatter.FrontMatterError):
            meta = {}
    tz, out = _zone(_tz(proj)), []
    for d in ds:
        st = _state(proj, d["name"])
        run, t = st.get("run"), schema.parse_timestamp(st["next"]) if st.get("next") else None
        status = "running" if run and run["state"] == "running" else "stopped" if _closed(meta) else \
            "paused" if d.get("paused") else "held" if run else \
            "overdue" if t and now - t > timedelta(seconds=OVERDUE_S) else "scheduled"
        on = status not in ("stopped", "paused") and t is not None
        out.append(dict(
            d, status=status, next_t=t if on else None, next=local(st["next"], tz) if on else "",
            run=run, last=st.get("last"), last_text=run_text(st["last"], tz) if st.get("last") else "",
            run_text="run %d %s" % (run["n"], run_text(run, tz)) if run else "",
            what=command(d) if d.get("command") else "step: " + " ".join(d["step"].split()),
            failing=(st.get("last") or {}).get("state") == "failed", new=bool(st.get("news"))))
    return out


def armed(proj, meta=None, now=None):
    """The rows that will run by themselves, soonest first; [] if they can't be read."""
    if not os.path.exists(_file(proj)):
        return []
    try:
        rs = [r for r in rows(proj, meta, now) if r["next_t"] is not None]
    except (ScheduleError, OSError, ValueError, KeyError):
        return []
    return sorted(rs, key=lambda r: r["next_t"])


def brief(rs):
    """One line for the ball: what comes next (``rs``: ``armed``)."""
    r = rs[0]
    t = {"held": "%s waits: %s" % (r["name"], (r["run"] or {}).get("why") or "starting"),
         "running": "%s is running" % r["name"],
         "overdue": "%s is overdue since %s: is wpkd running?" % (r["name"], r["next"])}.get(
        r["status"], "%s runs %s" % (r["name"], r["next"]))
    if r["failing"] and r["status"] != "running":
        t += " (its last run failed)"
    return t + (" (+%d more)" % (len(rs) - 1) if len(rs) > 1 else "")


def lines(proj):
    """``wpk schedule list``."""
    out = []
    for r in rows(proj):
        out.append("%-16s %-10s every %s%s" % (r["name"], {"stopped": "Stopped"}.get(
            r["status"], r["status"].capitalize()), r["every"], ", next %s" % r["next"] if r["next"] else ""))
        out.append("    %s" % r["what"][:110])
        if r["status"] == "overdue":
            out.append("    overdue: nothing has started it. Is `wpk serve` running?")
        if r["run_text"]:
            out.append("    now:  %s" % r["run_text"])
        out.append("    last: %s" % (r["last_text"] or "never run"))
    return out or ["no schedules; add one: wpk schedule add NAME --every \"monday 05:41\" -- <command>"]
