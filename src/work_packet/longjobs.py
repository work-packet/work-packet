"""Long jobs: a command a step starts and its packet sleeps on (docs/long-jobs.md).

``wpk job submit --time 6h --name regress -- make regress`` asks; the scheduler starts it on
the project's backend (local, SLURM, LSF), so the agent never names one and the job outlives
the step. The packet ends its step with ``resume: wait job regress`` and holds no slot. It
wakes when the job ends, however it ends, or when the job itself says something
(``wpk job signal``).

A job is ``<packet>/jobs/<id>/``, kept as history:

- ``job.json``: the record. Only the scheduler writes it after the submit.
- ``started.json``, ``result.json``: written by the job's own wrapper (``execute``). The exit
  status comes from there; the batch system is only asked whether a job without one is alive.
- ``log``, ``signals.jsonl``, ``cancel.json`` (asked for), ``shown.json`` (what a prompt told).

``$WPK_HOME/sched/cmd/<id>`` points at each job that has not ended. These are not
``sched/jobs`` records: a restart does not wait for them, and no gate takes them for steps.
"""

import dataclasses
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
import uuid

from . import clock, fsutil, schema

QUEUED, SUBMITTING, PENDING, RUNNING, ENDED = "QUEUED", "SUBMITTING", "PENDING", "RUNNING", "ENDED"
HOURS, CORES = 24, 16           # a project's caps, unless project.toml has job_hours, job_cores
KEEP = 50                       # ended jobs kept per packet
GONE_S = 60                     # ended per the batch system, with no result: wait this for the file
HARD_S = 60                     # a cancelled job still there after this is killed
KILL_S = 20                     # the wrapper: from TERM to KILL
MARGIN_S = 300                  # the batch system's limit is this much later than the wrapper's
TAIL_BAD, TAIL_OK, TAIL_MAX = 40, 12, 6000
SHOW = 12                       # jobs described in a prompt
SIGNAL_MAX = 500
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
# Not handed to a job: another session's or allocation's, or a secret (this goes through a file).
_ENV_DROP = re.compile(r"^(CLAUDE|ANTHROPIC|CODEX|OPENAI|SLURM|SBATCH|LSB_|LSF_|LS_|SSH_|XDG_RUNTIME|TMP|TEMP|"
                       r"DISPLAY|HOSTNAME|WPK_(ATTEMPT|DEADLINE|STARTED_AT|WARN_AT|DAEMON|DFM))"
                       r"|TOKEN|SECRET|PASSW|CREDENTIAL|API_?KEY", re.I)


class LongJobError(Exception):
    pass


def _ts():
    return schema.format_timestamp(clock.now())


def _age(ts):
    try:
        return (clock.now() - schema.parse_timestamp(ts)).total_seconds()
    except (TypeError, ValueError):
        return 0.0


def _read(p):
    try:
        with open(p, encoding="utf-8") as fp:
            d = json.load(fp)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _write(p, d):
    fsutil.atomic_write(p, json.dumps(d, indent=1, sort_keys=True) + "\n")


def _live_dir(h=None):
    from .sched.config import sched_dir
    return os.path.join(sched_dir(h), "cmd")


def folder(pkt_path, jid):
    return os.path.join(pkt_path, "jobs", jid)


def _dir(r):
    return folder(r["path"], r["id"])


def _save(r):
    _write(os.path.join(_dir(r), "job.json"), r)


def signals(r):
    try:
        with open(os.path.join(_dir(r), "signals.jsonl"), encoding="utf-8") as fp:
            return [json.loads(ln) for ln in fp if ln.endswith("\n")]
    except (OSError, ValueError):
        return []


def of_packet(pkt):
    """The packet's jobs, oldest first."""
    try:
        ids = os.listdir(os.path.join(pkt.path, "jobs"))
    except OSError:
        return []
    out = [_read(os.path.join(pkt.path, "jobs", i, "job.json")) for i in ids]
    return sorted((r for r in out if r), key=lambda r: (r["submitted"], r.get("n", 0)))


def live(h=None):
    """Every job that has not ended, oldest first."""
    out = []
    try:
        ids = os.listdir(_live_dir(h))
    except OSError:
        return []
    for i in ids:
        p = _read(os.path.join(_live_dir(h), i))
        r = p and _read(os.path.join(p["dir"], "job.json"))
        if r:
            out.append(r)
        elif p and not os.path.isdir(p["dir"]):         # its packet was removed
            _forget(i, h)
    return sorted(out, key=lambda r: (r["submitted"], r.get("n", 0)))


def _forget(jid, h=None):
    try:
        os.unlink(os.path.join(_live_dir(h), jid))
    except OSError:
        pass


def own(pkt):
    """``of_packet`` without a schedule's runs (schedules.py): those are the project's, so no
    prompt tells of them, ``wait jobs`` leaves them out and the packet can finish without them."""
    return [r for r in of_packet(pkt) if not r.get("schedule")]


def find(pkt, name):
    """The packet's newest job with this name or id, or None."""
    got = [r for r in of_packet(pkt) if name in (r["name"], r["id"])]
    return got[-1] if got else None


# --- asking -----------------------------------------------------------------------------------

def caps(proj):
    """(hours one job may ask for, cores all of a project's jobs may hold)."""
    from . import project
    try:
        d = project.load_project(proj) or {}
    except (OSError, ValueError, project.ProjectError):
        d = {}
    return d.get("job_hours", HOURS), d.get("job_cores", CORES)


def _over(what, asked, cap, key, value):
    return "%s: this project's jobs may have %s. If the work needs more, ask the owner: an `ask:` " \
        "question with `sets: {%s: %s}` raises it when they say yes" % (
            what % asked, cap, key, value)


def submit(pkt, cmd, time_s, name=None, size=None, cpus=None, mem=None, cwd=None, by=None, h=None,
           env=None, schedule=None):
    """Ask for a job. Returns its record, QUEUED: the scheduler starts it. ``schedule``: the
    run of a schedule it is, ``{"name", "n"}`` (schedules.py)."""
    from . import registry
    from .packet import user
    from .project import project_of
    from .sched import config as sconfig
    env = dict(os.environ if env is None else env)
    if not cmd:
        raise LongJobError("no command: wpk job submit --time 2h -- <command>")
    if not time_s:
        raise LongJobError("--time is required: the job is stopped after it. Such as --time 2h")
    cfg = sconfig.load(h)
    z = sconfig.size(cfg, size or cfg["default_size"])
    if z is None:
        raise LongJobError("no size %r; the sizes are %s" % (size, "; ".join(
            "%s (%s)" % (n, s.describe()) for n, s in sconfig.sizes(cfg).items())))
    n, mb = cpus or z.cpus, schema.parse_mem(mem) if mem else z.mem_mb
    proj = project_of(pkt.path)
    e = next((x for x in registry.entries(h) if proj and os.path.realpath(x["path"])
              == os.path.realpath(proj)), None)
    if e is None:
        raise LongJobError("%s is not a registered packet, so nothing would start its job"
                           % pkt.path)
    hours, cores = caps(proj)
    if time_s > hours * 3600:
        raise LongJobError(_over("--time %s is too long", sconfig.fmt_dur(time_s), "%g h each" % hours,
                                 "job_hours", -(-time_s // 3600)))
    if n > cores:
        raise LongJobError(_over("%d cores is too many", n, "%d in all" % cores, "job_cores", n))
    mine = of_packet(pkt)
    if name is not None and not _NAME.match(name):
        raise LongJobError("a job's name is lower-case letters, digits, - and _, such as regress-2")
    if name is None:
        base = re.sub(r"[^a-z0-9_-]+", "-", os.path.basename(cmd[0].split()[0]).lower()).strip("-_") \
            or "job"
        taken = {r["name"] for r in mine}
        name = next(x for x in [base[:30]] + ["%s-%d" % (base[:30], i) for i in range(2, 9999)]
                    if x not in taken)
    if any(r["name"] == name and r["state"] != ENDED for r in mine):
        raise LongJobError("job %s has not ended: wait for it, cancel it, or use another name" % name)
    tag = (schedule or {}).get("name")      # each schedule's runs, and the packet's own, apart
    for r in [r for r in mine if r["state"] == ENDED and
              (r.get("schedule") or {}).get("name") == tag][:-KEEP]:
        import shutil
        shutil.rmtree(_dir(r), ignore_errors=True)
    jid = uuid.uuid4().hex[:8]
    r = {"id": jid, "name": name, "cmd": list(cmd), "cwd": os.path.abspath(cwd or os.getcwd()),
         "wpid": pkt.wpid, "path": os.path.abspath(pkt.path), "project": e["name"],
         "step": int(env["WPK_STEP"]) if (env.get("WPK_STEP") or "").isdigit() else None,
         "by": by or user(), "size": z.name, "cpus": n, "mem_mb": mb, "time_s": int(time_s),
         "submitted": _ts(), "n": (mine[-1].get("n", 0) + 1) if mine else 1, "state": QUEUED}
    if schedule:
        r["schedule"] = dict(schedule)
    os.makedirs(_dir(r))
    keep = {k: v for k, v in env.items() if not _ENV_DROP.search(k)}
    keep["WPK_WPID"] = pkt.wpid
    if env.get("WPK_STEP"):
        # Still an agent's (it may not do what only the owner may), but not the step's own:
        # whatever carries the step's number is killed when the step ends (procs.py).
        keep["WPK_STEP"] = "0"
    fd = os.open(os.path.join(_dir(r), "env.json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fp:
        json.dump(keep, fp)
    _save(r)
    os.makedirs(_live_dir(h), exist_ok=True)
    _write(os.path.join(_live_dir(h), jid), {"dir": _dir(r)})
    return r


def cancel(r, by=None):
    if r["state"] == ENDED:
        return False
    p = os.path.join(_dir(r), "cancel.json")
    if not os.path.exists(p):
        _write(p, {"t": _ts(), "by": by})
    return True


def say(text, env=None):
    """``wpk job signal``, from inside a job: wake the packet that waits for it."""
    env = os.environ if env is None else env
    d = env.get("WPK_JOB_DIR")
    if not d or not os.path.isdir(d):
        raise LongJobError("only a command that `wpk job submit` started can signal")
    text = " ".join(text.split())[:SIGNAL_MAX]
    if not text:
        raise LongJobError("say what happened: wpk job signal \"first 100 seeds passed\"")
    fsutil.append_line(os.path.join(d, "signals.jsonl"), json.dumps({"t": _ts(), "text": text}))


# --- the job itself -----------------------------------------------------------------------------

def execute(d):
    """``wpk job exec DIR``: run the command, on whatever host the batch system chose."""
    from .lease import batch_job
    r = _read(os.path.join(d, "job.json"))
    if r is None:
        return 2
    try:                                # once: a requeued or twice submitted job does nothing
        fd = os.open(os.path.join(d, "started.json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        return 0
    import socket
    with os.fdopen(fd, "w") as fp:
        json.dump({"t": _ts(), "host": socket.gethostname(), "pid": os.getpid(), "ref": batch_job()}, fp)
    env = dict(os.environ)
    env.update(_read(os.path.join(d, "env.json")) or {})
    here = os.environ.get("PATH", "")   # the node's too: its `wpk`, for `wpk job signal`
    if here and here != env.get("PATH"):
        env["PATH"] = "%s:%s" % (env.get("PATH", ""), here)
    env.update(WPK_JOB=r["name"], WPK_JOB_DIR=d, WPK_CPUS=str(r["cpus"]), WPK_MEM_MB=str(r["mem_mb"]))
    try:
        os.unlink(os.path.join(d, "env.json"))
    except OSError:
        pass
    how, stop = [], {"p": None}

    def end(sig, frame=None):
        how.append("cancelled")
        if stop["p"] is not None:
            _killpg(stop["p"].pid, signal.SIGTERM)
            signal.alarm(KILL_S)

    signal.signal(signal.SIGTERM, end)
    signal.signal(signal.SIGINT, end)
    signal.signal(signal.SIGALRM, lambda s, f: _killpg(stop["p"].pid, signal.SIGKILL))
    code = 127
    cmd = r["cmd"] if len(r["cmd"]) > 1 else ["sh", "-c", r["cmd"][0]]
    with open(os.path.join(d, "log"), "ab") as log:
        try:
            p = stop["p"] = subprocess.Popen(cmd, cwd=r["cwd"], env=env, stdin=subprocess.DEVNULL,
                                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            if how:                     # told to stop while it was starting
                end(signal.SIGTERM)
            try:
                code = p.wait(timeout=r["time_s"])
            except subprocess.TimeoutExpired:
                how.insert(0, "timeout")
                _killpg(p.pid, signal.SIGTERM)
                signal.alarm(KILL_S)
                code = p.wait()
            signal.alarm(0)
            code = 128 - code if code < 0 else code
        except OSError as e:
            log.write(("wpk job: %s\n" % e).encode())
    _write(os.path.join(d, "result.json"), {"t": _ts(), "code": code, "how": how[0] if how else "exited"})
    return code


def _killpg(pid, sig):
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


# --- the scheduler's part -------------------------------------------------------------------------

def name_of(h, r):
    from .sched.dispatcher import home_id
    return "wpkjob:%s:%s" % (home_id(h), r["name"])


def run(h, backend, cfg, poll=True):
    """One pass: start what is asked for, and look at what runs. ``poll``: ask the batch
    system too, not only the files. Returns the jobs that ended or have something to say."""
    from . import registry
    from .sched import events
    h = h or registry.home()
    recs, news = live(h), []
    if not recs:
        return news
    refs, states, up = [r["ref"] for r in recs if r.get("ref") and r["backend"] == backend.name], {}, False
    if poll and refs:
        from .sched.backends import BackendError
        try:
            states, up = backend.poll(refs), True
        except BackendError as e:
            _log().warning("cannot poll jobs: %s", e)
    for r in recs:
        was = dict(r)
        try:
            _one(r, recs, states.get(r.get("ref")), up, backend, cfg, h)
        except Exception:               # noqa: BLE001 - one job never stops the others
            _log().exception("job %s of %s", r["name"], r["project"])
            continue
        r["signals"] = len(signals(r))
        if r != was:
            _save(r)
        if r["state"] == ENDED:
            _forget(r["id"], h)
        if r["state"] != was["state"] or r["signals"] != was.get("signals", 0):
            news.append(r)
            events.append("cmd_" + r["state"].lower(), h=h, job=r["id"], ref=r.get("ref"), name=r["name"],
                          project=r["project"], wpid=r["wpid"], cpus=r["cpus"], size=r["size"],
                          host=r.get("host"), code=r.get("code"), how=r.get("how"))
    return news


def _log():
    import logging
    return logging.getLogger("wpk.jobs")


def _end(r, how, code=None, t=None):
    r.pop("why", None)
    r.update(state=ENDED, how=how, code=code, ended=t or _ts())


def _dropped(r):
    from . import frontmatter
    from .packet import Packet
    try:
        return Packet(r["path"]).load_status()[0].get("lifecycle") == "dropped"
    except (OSError, frontmatter.FrontMatterError):
        return False


def _one(r, recs, st, up, backend, cfg, h):
    from .sched.backends import DONE, LOST
    d = _dir(r)
    began, res = _read(os.path.join(d, "started.json")), _read(os.path.join(d, "result.json"))
    if began:
        r["started"], r["host"] = began["t"], began["host"]
        r["ref"] = began.get("ref") or r.get("ref")     # of two submitted, the one that runs
    if res:
        return _end(r, res["how"], res["code"], res["t"])
    if _dropped(r):
        cancel(r, "wpk: the packet was dropped")
    stop = _read(os.path.join(d, "cancel.json"))
    if r["state"] in (QUEUED, SUBMITTING) and not began:
        if stop:
            return _end(r, "cancelled")
        return _start(r, recs, backend, cfg, h)
    if stop and r["backend"] == backend.name:
        if not r.get("cancel"):
            r["cancel"] = _ts()
            backend.cancel(r["ref"], hard=not began)
        elif _age(r["cancel"]) > HARD_S:
            backend.cancel(r["ref"], hard=True)
    if began:
        r["state"] = RUNNING
    if not up or st is None:
        return None
    if st.host:
        r["host"] = r.get("host") or st.host
    if st.state not in (DONE, LOST):
        r.pop("gone", None)
        return None
    if st.unknown and not began:
        from .sched.dispatcher import unknown_grace
        if _age(r["submitted_to"]) < unknown_grace(cfg):
            return None
    # It is gone, but wrote no result: killed outright, or a shared disk that lags.
    r.setdefault("gone", _ts())
    if _age(r["gone"]) >= GONE_S or (stop and not began):
        _end(r, "cancelled" if stop else "lost", st.code)
        if not stop:
            from .sched.dispatcher import _last_line
            r["why"] = "; ".join(x for x in (st.reason or "its process went away without a result",
                                             _last_line(os.path.join(d, "launch.log"))) if x)
    return None


def _start(r, recs, backend, cfg, h):
    from .sched import config as sconfig, control
    from .sched.backends import BackendError, Task
    from .sched import gates, jobs
    r["why"] = None
    if control.read_mode(h, cfg).get("mode", "run") != "run":
        r["why"] = "the pool is stopped"
        return
    from . import ptree, registry
    e = registry.get(r["project"], h)
    held = e and ptree.held(e, h)
    if held:
        r["why"] = "%s is on hold or frozen" % held["name"]
        return
    out = [x for x in recs if x["state"] in (SUBMITTING, PENDING, RUNNING) and x["id"] != r["id"]]
    used = sum(x["cpus"] for x in out if x["project"] == r["project"])
    cap = caps(e["path"])[1] if e else CORES
    if used and used + r["cpus"] > cap:
        r["why"] = "the project's other jobs hold %d of its %d cores" % (used, cap)
        return
    if backend.name == "local":         # a batch system places its own
        lim = sconfig.pool_limits(cfg, h)
        busy = gates.Usage.of(jobs.all(h)).cores + sum(x["cpus"] for x in out)
        if lim.cores and r["cpus"] > lim.cores:
            _end(r, "refused")
            r["why"] = "it asks for %d cores; this pool has %d" % (r["cpus"], lim.cores)
            return
        if lim.cores and busy + r["cpus"] > lim.cores:
            r["why"] = "%d of the pool's %d cores are in use" % (busy, lim.cores)
            return
    z = sconfig.size(cfg, r["size"]) or sconfig.size(cfg, cfg["default_size"])
    z = dataclasses.replace(z, cpus=r["cpus"], mem_mb=r["mem_mb"], time_s=r["time_s"] + MARGIN_S)
    r.update(state=SUBMITTING, backend=backend.name)
    _save(r)                            # a crash from here submits it again, and only one runs
    try:
        r["ref"] = backend.submit(Task(
            job_id=r["id"], kind="cmd", project=r["project"], wpid=r["wpid"], path=r["path"], size=z,
            log=os.path.join(_dir(r), "launch.log"), name=name_of(h, r),
            argv=[sys.executable, "-m", "work_packet", "job", "exec", _dir(r)]))
    except BackendError as ex:
        n = r["tries"] = r.get("tries", 0) + 1
        r.update(state=QUEUED, why="could not submit: %s" % ex)
        if n >= 5:
            _end(r, "refused")
            r["why"] = "could not submit: %s" % ex
        return
    r.update(state=PENDING, submitted_to=_ts())
    r.pop("why", None)


# --- waiting for one ----------------------------------------------------------------------------

def resolve(pkt, target):
    """A ``wait`` target, ``job:<name>[:started]`` or ``jobs``, by id: (list, None) or
    (None, why)."""
    if target == "jobs":
        got = ["job:" + r["id"] for r in own(pkt) if r["state"] != ENDED]
        return (got, None) if got else (None, "wait jobs, but no job of this packet is running")
    _, name, *rest = target.split(":")
    r = find(pkt, name)
    if r is None:
        return None, "wait job %s: no such job (known: %s). Start it with `wpk job submit`" % (
            name, ", ".join(x["name"] for x in of_packet(pkt)[-8:]) or "none")
    return ["job:%s%s" % (r["id"], "".join(":" + x for x in rest))], None


def _target(pkt, target):
    _, jid, *rest = target.split(":")
    return _read(os.path.join(folder(pkt.path, jid), "job.json")), rest


def done(pkt, target):
    r, rest = _target(pkt, target)
    return r is None or r["state"] == ENDED or (rest == ["started"] and r["state"] == RUNNING)


def spoke(pkt, target):
    """The job said something no prompt has shown."""
    r, _ = _target(pkt, target)
    return bool(r) and r.get("signals", 0) > (_read(os.path.join(_dir(r), "shown.json")) or {}).get(
        "signals", 0)


def unfinished(pkt):
    return [r["name"] for r in own(pkt) if r["state"] != ENDED]


# --- telling --------------------------------------------------------------------------------------

def took(r):
    a, b = r.get("started"), r.get("ended")
    if not a:
        return ""
    s = (schema.parse_timestamp(b) - schema.parse_timestamp(a)).total_seconds() if b else _age(a)
    return "%dh%02dm" % (s // 3600, s % 3600 // 60) if s >= 3600 else "%dm%02ds" % (s // 60, s % 60)


def state_text(r):
    if r["state"] == ENDED:
        t = {"exited": "passed (exit 0)" if r["code"] == 0 else "FAILED (exit %s)" % r["code"],
             "timeout": "STOPPED at its time limit", "cancelled": "cancelled", "lost": "LOST",
             "refused": "NOT STARTED"}[r["how"]]
        if took(r):
            t += " after %s" % took(r)
    elif r["state"] == RUNNING:
        t = "running for %s" % took(r)
    else:
        t = "waiting to start"
    return t + (": %s" % r["why"] if r.get("why") else "")


def command(r):
    return r["cmd"][0] if len(r["cmd"]) == 1 else " ".join(shlex.quote(c) for c in r["cmd"])


def tail(r, n):
    try:
        with open(os.path.join(_dir(r), "log"), "rb") as fp:
            fp.seek(0, 2)
            fp.seek(max(0, fp.tell() - TAIL_MAX))
            return "\n".join(fp.read().decode("utf-8", "replace").splitlines()[-n:])
    except OSError:
        return ""


def section(pkt, step):
    """The prompt's "Jobs": what has not ended, and what ended since a step was told. Notes
    what it shows, so a signal wakes the packet once."""
    out = []
    for r in own(pkt):
        p = os.path.join(_dir(r), "shown.json")
        shown, said = _read(p) or {}, signals(r)
        if r["state"] == ENDED and shown.get("ended", step) != step:
            continue
        new = said[shown.get("before", 0) if shown.get("step") == step else shown.get("signals", 0):]
        out.append((r, new))
        if len(out) <= SHOW:
            _write(p, {"signals": len(said), "step": step, "before": len(said) - len(new),
                       **({"ended": step} if r["state"] == ENDED else {})})
    if not out:
        return ""
    txt = ["## Jobs", "", "Long commands this packet started (`wpk job`).", ""]
    for r, new in out[:SHOW]:
        txt.append("- **%s**: %s. `%s`, log `%s`" % (
            r["name"], state_text(r), command(r)[:200], os.path.join(_dir(r), "log")))
        txt += ["  - it said, %s: %s" % (s["t"], s["text"]) for s in new[-10:]]
        if r["state"] == ENDED:
            t = tail(r, TAIL_OK if r["how"] == "exited" and r["code"] == 0 else TAIL_BAD)
            if t:
                from .prompt import _fence
                f = _fence(t)
                txt += ["", "  The end of its log:", "", f, t, f, ""]
    if len(out) > SHOW:
        txt.append("- and %d more: `wpk job ls`" % (len(out) - SHOW))
    return "\n".join(txt) + "\n\n"


def lines(pkt):
    """``wpk job ls``."""
    return ["%-20s %-9s %3d cores  %s  %s" % (r["name"], r["id"], r["cpus"], state_text(r), command(r)[:80])
            for r in of_packet(pkt)] or ["no jobs"]
