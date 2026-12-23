"""The ``slurm`` backend: one ``sbatch`` job per step (docs/scheduler.md §5.1, §5.5).

Polite to the controller: one ``squeue`` for every live job per poll, and
``sacct`` only for jobs that have left the queue.
"""

import os
import re
import shlex
import subprocess
import sys

from ... import schema
from ..capacity import Node
from . import DONE, LOST, PENDING, RUNNING, Backend, BackendError, JobState, unknown

TIMEOUT_S = 30                  # a command slower than this counts as the controller down
MARGIN_S = 300                  # run limit beyond the step timeout: the step ends itself first

QUEUED = {"PENDING": PENDING, "CONFIGURING": PENDING, "REQUEUED": PENDING,
          "REQUEUE_HOLD": PENDING, "RESV_DEL_HOLD": PENDING, "SUSPENDED": RUNNING,
          "RUNNING": RUNNING, "COMPLETING": RUNNING, "STAGE_OUT": RUNNING, "SIGNALING": RUNNING,
          "RESIZING": RUNNING}
# Ended by the farm, not the work: retried without counting the attempt (§5.5).
FARM = {"PREEMPTED": "preempted", "NODE_FAIL": "node failure", "BOOT_FAIL": "node boot failure",
        "DEADLINE": "deadline", "REVOKED": "revoked", "LAUNCH_FAILED": "launch failed"}


# Node states (and flags, "MIXED+DRAIN") in which a node starts no new job of ours.
NODE_OFF = ("DOWN", "DRAIN", "FAIL", "ERROR", "MAINT", "RESERVED", "NOT_RESPONDING", "UNKNOWN",
            "FUTURE", "INVAL", "REBOOT", "POWERING_DOWN", "BLOCKED")


def parse_node(line):
    """A ``scontrol show node -o`` line as a ``capacity.Node``, or None."""
    def get(key, default=""):
        m = re.search(r"(?:^|\s)%s=(\S*)" % key, line)     # the first: Reason= is free text, last
        return m.group(1) if m and m.group(1) != "(null)" else default

    def num(key, default=0):
        v = get(key)
        return int(v) if v.isdigit() else default
    name = get("NodeName")
    if not name:
        return None
    state = get("State")
    cpus = num("CPUEfctv", num("CPUTot"))
    mem = num("RealMemory") - num("MemSpecLimit")
    off = "*" in state or not state or any(w.startswith(NODE_OFF) for w in state.split("+"))
    return Node(name=name, cpus=cpus, mem_mb=mem, free_cpus=cpus - num("CPUAlloc"),
                free_mem_mb=mem - num("AllocMem"), up=not off, state=state,
                weight=num("Weight", 1), threads=max(1, num("ThreadsPerCore", 1)),
                features=tuple(x for x in get("ActiveFeatures").split(",") if x),
                partitions=tuple(x for x in get("Partitions").split(",") if x))


def has_features(expr, features):
    """Does a node with ``features`` meet a ``--constraint``? ``a&b`` and ``a|b``
    are read; anything else passes, and SLURM decides."""
    if not re.fullmatch(r"[\w.\-]+([&|,][\w.\-]+)*", expr):
        return True
    return any(all(w in features for w in re.split("[&,]", alt)) for alt in expr.split("|"))


PLACING = {"-w": "nodelist", "--nodelist": "nodelist", "-x": "exclude", "--exclude": "exclude",
           "-C": "constraint", "--constraint": "constraint", "-p": "partition",
           "--partition": "partition", "--prefer": "prefer"}


def placing(extra):
    """The options in ``extra`` that choose nodes: {nodelist, exclude, constraint,
    partition, prefer: value, exclusive: True}."""
    out, i, extra = {}, 0, list(extra)
    while i < len(extra):
        a = extra[i]
        key, eq, val = a.partition("=")
        if a == "--exclusive":
            out["exclusive"] = True
        elif a in PLACING and i + 1 < len(extra):
            out[PLACING[a]] = extra[i + 1]
            i += 1
        elif eq and key.startswith("--") and key in PLACING:
            out[PLACING[key]] = val
        elif a[:2] in PLACING and not a.startswith("--") and len(a) > 2:
            out[PLACING[a[:2]]] = a[2:]
        i += 1
    return out


def hhmmss(s):
    s = int(s)
    return "%d:%02d:%02d" % (s // 3600, s % 3600 // 60, s % 60)


def cpu_seconds(v):
    """sacct ``TotalCPU``: ``MM:SS.mmm``, ``HH:MM:SS`` or ``D-HH:MM:SS``."""
    if not v:
        return None
    days = 0
    if "-" in v:
        d, v = v.split("-", 1)
        days = int(d)
    try:
        parts = [float(x) for x in v.split(":")]
    except ValueError:
        return None
    while len(parts) < 3:
        parts.insert(0, 0.0)
    h, m, sec = parts
    return days * 86400 + h * 3600 + m * 60 + sec


def mem_mb(v):
    """sacct ``MaxRSS`` (``77604K``, ``1.5G``, bytes without a letter) in MB, or None."""
    m = re.match(r"([\d.]+)([KMGT]?)$", v or "")
    if not m:
        return None
    return int(float(m.group(1)) * {"": 1 / 1048576, "K": 1 / 1024, "M": 1, "G": 1024,
                                    "T": 1048576}[m.group(2)])


def utc(v):
    """sacct's ``Start`` (the controller's local time, no zone) as ``...Z``, or None."""
    from datetime import datetime
    try:
        return schema.format_timestamp(datetime.strptime(v, "%Y-%m-%dT%H:%M:%S").astimezone())
    except (TypeError, ValueError):
        return None


def on_node(argv):
    """An IDE job's ``argv`` with this process's interpreter, a path on this
    host that the node may not have, as ``python3``: found on the node through
    node_env's PATH, as ``wpk`` is for a step."""
    return ["python3" if a == sys.executable else a for a in argv]


def node_command(cfg, path, lost=None, size=None, argv=None):
    """What a job runs: ``node_env``, the size's ``env`` lines, and ``wpk step``
    (or ``argv``, an IDE job's command: it gets the same environment, so
    ``claude`` and ``codex`` in its terminals are set up like a step's)."""
    have = []
    if argv:
        cmd = " ".join(shlex.quote(a) for a in on_node(argv))
    else:
        cmd = "wpk step %s" % shlex.quote(path)
        if lost:
            cmd += " --lost %s" % shlex.quote(lost)
        if size is not None:            # for the step's prompt, and for its scripts
            have = ["export WPK_CPUS=%d" % size.cpus +
                    (" WPK_MEM_MB=%d" % size.mem_mb if size.mem_mb else "")]
    lines = [(cfg.get("node_env") or "").strip()]
    lines += (size.env if size is not None else "").splitlines()
    env = " && ".join([x.strip() for x in lines if x.strip()] + have)
    return "%s && exec %s" % (env, cmd) if env else "exec " + cmd


class Slurm(Backend):
    name = "slurm"
    poll_s = 15.0
    holds_room_while_pending = True

    def __init__(self, cfg, h=None):
        self.cfg = cfg
        self.h = h
        s = cfg.get("slurm") or {}
        self.bin = s.get("bin", "")
        self.common = {"partition": s.get("partition", ""), "account": s.get("account", ""),
                       "extra": list(s.get("extra") or ())}
        if s.get("poll"):
            self.poll_s = float(schema.parse_duration(s["poll"]))
        self.step_timeout_s = schema.parse_duration(cfg.get("step_timeout", "120m"))

    def _run(self, name, args, ok_codes=(0,)):
        argv = [os.path.join(self.bin, name) if self.bin else name] + list(args)
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT_S,
                               stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise BackendError("%s: %s" % (name, e)) from None
        if p.returncode not in ok_codes:
            raise BackendError("%s: %s" % (name, (p.stderr or p.stdout).strip().splitlines()[-1:]
                                           or "exit %d" % p.returncode))
        return p

    def submit_argv(self, task):
        z = task.size
        limit = z.time_s or (self.step_timeout_s + MARGIN_S)
        argv = ["--parsable", "-J", task.name, "-t", hhmmss(limit), "-c", str(z.cpus)]
        if z.mem_mb:
            argv += ["--mem", "%dM" % z.mem_mb]
        part = z.partition or self.common["partition"]
        if part:
            argv += ["-p", part]
        if self.common["account"]:
            argv += ["--account", self.common["account"]]
        if z.constraint:
            argv += ["--constraint", z.constraint]
        argv += self.common["extra"] + list(z.extra)
        argv += ["-o", task.log]
        cmd = node_command(self.cfg, task.path, task.lost, z, argv=task.argv)
        return argv + ["--wrap", cmd]

    def submit(self, task):
        os.makedirs(os.path.dirname(task.log), exist_ok=True)
        p = self._run("sbatch", self.submit_argv(task))
        out = p.stdout.strip().splitlines()
        jid = out[-1].split(";")[0].strip() if out else ""
        if not jid.isdigit():
            raise BackendError("sbatch printed no job ID: %r" % p.stdout[:200])
        return jid

    def _queue(self):
        """{job id: (state, name, nodes, start)} of this user's jobs in the queue; nodes
        is "" until the job has them."""
        p = self._run("squeue", ["--me", "-h", "-o", "%i|%T|%N|%S|%j"])
        out = {}
        for line in p.stdout.splitlines():
            parts = line.strip().split("|", 4)
            if len(parts) == 5:
                out[parts[0]] = (parts[1], parts[4], parts[2], parts[3])
        return out

    def _acct(self, ids):
        # Not -X: the allocation line alone reports no CPU time; without it the
        # job's line sums its steps' (TotalCPU).
        p = self._run("sacct", ["-j", ",".join(ids), "-n", "-P", "-o",
                                "JobID,State,ExitCode,Start,End,TotalCPU,NodeList,MaxRSS"])
        out, peak = {}, {}
        for line in p.stdout.splitlines():
            f = line.strip().split("|")
            if len(f) >= 6 and f[0] in ids:
                out[f[0]] = f
            elif len(f) >= 8:           # the peak is on a job's steps' lines only
                jid, mb = f[0].split(".")[0], mem_mb(f[7])
                if mb is not None:
                    peak[jid] = max(mb, peak.get(jid, 0))
        for jid, f in out.items():
            out[jid] = f[:7] + [""] * (7 - len(f)) + [peak.get(jid)]
        return out

    def poll(self, refs):
        refs = [r for r in refs if r]
        if not refs:
            return {}
        q = self._queue()
        out, gone = {}, []
        for r in refs:
            if r in q:
                state, _, nodes, start = q[r]
                state = QUEUED.get(state, RUNNING)
                # a pending job's start is only SLURM's guess
                out[r] = JobState(state, host=nodes or None,
                                  started=utc(start) if state == RUNNING else None)
            else:
                gone.append(r)
        if gone:
            acct = self._acct(gone)
            for r in gone:
                f = acct.get(r)
                out[r] = self._ended(f) if f else unknown()
        return out

    @staticmethod
    def _ended(f):
        _, state, exitcode, start, end, cpu = f[:6]
        host = f[6] if len(f) > 6 and f[6] not in ("", "None assigned") else None
        peak = f[7] if len(f) > 7 else None
        word = state.split()[0] if state else ""
        try:
            code = int(exitcode.split(":")[0])
        except ValueError:
            code = None
        cpu_s = cpu_seconds(cpu)
        started, ended = utc(start), utc(end)
        if word in QUEUED:               # sacct can be ahead of squeue for a moment
            return JobState(QUEUED[word])
        if word in FARM:
            return JobState(LOST, reason=FARM[word], counted=False, started=started,
                            ended=ended, cpu_s=cpu_s, host=host)
        if word == "CANCELLED":
            return JobState(LOST, code=code, reason="cancelled (%s)" % state, counted=False,
                            started=started, ended=ended, cpu_s=cpu_s, host=host)
        # COMPLETED, FAILED, TIMEOUT (the step ran out of time: counted, as a step
        # timeout is), OUT_OF_MEMORY (the work's own doing): the executor decides.
        return JobState(DONE, code=code, started=started, ended=ended, cpu_s=cpu_s,
                        reason=word.lower() if word != "COMPLETED" else None, host=host,
                        peak_mb=peak)

    def cancel(self, ref, hard=False):
        if hard:
            self._run("scancel", [ref], ok_codes=(0, 1))
            return
        try:
            self._run("scancel", ["--signal=TERM", "--full", ref])
        except BackendError:             # still pending: withdraw it
            self._run("scancel", [ref], ok_codes=(0, 1))

    def list_ours(self):
        from ... import registry
        from ..dispatcher import home_id
        prefix = "wpk:%s:" % home_id(self.h or registry.home())
        return {jid: name for jid, (_, name, _, _) in self._queue().items() if name.startswith(prefix)}

    def running(self):
        return []

    def nodes(self):
        p = self._run("scontrol", ["show", "node", "-o"])
        return [n for n in map(parse_node, p.stdout.splitlines()) if n is not None]

    def placement(self, nodes, size):
        """As SLURM would: the size's partition, constraint and node options, then
        ``--prefer`` and the node's Weight. Whole cores, as select/cons_tres gives."""
        opt = placing(self.common["extra"] + list(size.extra))
        part = opt.get("partition") or size.partition or self.common["partition"]
        want = opt.get("constraint") or size.constraint
        only, never = opt.get("nodelist", ""), opt.get("exclude", "")
        out = []
        for n in nodes:
            if part and not set(part.split(",")) & set(n.partitions):
                continue
            if want and not has_features(want, n.features):
                continue
            if only and "[" not in only and n.name not in only.split(","):
                continue
            if never and "[" not in never and n.name in never.split(","):
                continue
            cpus, mem = -(-size.cpus // n.threads) * n.threads, size.mem_mb
            if opt.get("exclusive"):
                cpus = max(cpus, n.cpus)
            out.append((n, cpus, mem))
        pref = opt.get("prefer")
        out.sort(key=lambda x: (bool(pref) and not has_features(pref, x[0].features), x[0].weight))
        return out

