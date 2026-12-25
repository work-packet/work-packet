"""``wpk step`` and ``wpk recover``: one step of one packet (stage1-plan §4)."""

import dataclasses
import difflib
import functools
import glob
import json
import logging
import os
import re
import shutil
import time
import urllib.parse
import uuid
from dataclasses import dataclass

from . import (clock, docs, faults, frontmatter, fsutil, harness, journal, layout, livecard,
               model, notes, procs, profiles, prompt, questions, registry, report, schema, spawn,
               waiting, workspace)
from . import cost, hooks as hookmod, limits
from .lease import Lease, LeaseHeld
from .packet import Packet
from .project import ProjectError, project_of, settings

log = logging.getLogger("wpk")
OK, FAILED, NOT_RUNNABLE, LEASED, USAGE = 0, 1, 2, 3, 4
LEASE_MARGIN_S = 120


@dataclass
class Outcome:
    code: int
    msg: str


class UsageError(Exception):
    pass


# --- finding the packet ------------------------------------------------------

def resolve_packet(target):
    """A packet directory, project directory or name, or a unique WPID prefix."""
    try:
        return Packet(registry.resolve(target))
    except registry.LookupFailed as e:
        raise UsageError(str(e)) from None


def _context(target):
    pkt = resolve_packet(target)
    proj = project_of(pkt.path)
    if proj is None:
        raise UsageError("%s is not inside a project (no ../../project.toml)" % pkt.path)
    try:
        st = settings(proj)
    except ProjectError as e:
        raise UsageError(str(e)) from None
    return pkt, st


def _ts(dt=None):
    return schema.format_timestamp(dt or clock.now())


def _rmtree(p):
    if os.path.lexists(p):
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p)
        else:
            os.unlink(p)


# --- snapshot of committed files (E3) ----------------------------------------

def _snapshot(pkt):
    """{relpath: (kind, data)} for every file the model must not touch."""
    snap = {}

    def add(rel):
        p = os.path.join(pkt.path, rel)
        if os.path.islink(p):
            snap[rel] = ("l", os.readlink(p))
        elif os.path.isdir(p):
            snap[rel] = ("d", None)
            for n in sorted(os.listdir(p)):
                add(os.path.join(rel, n))
        elif os.path.isfile(p):
            with open(p, "rb") as fp:
                snap[rel] = ("f", fp.read())

    for top in ("status.md", "memento.md", "journal.jsonl", "state", "children", "identity"):
        if os.path.lexists(os.path.join(pkt.path, top)):
            add(top)
    return snap


# Journal records only the runner writes (or a hand-off, which goes through
# it). Any other valid record added while a step runs came from wpk outside the
# step: your own session's hook (hookcmd), the board (turn-waiting, seen), a
# request from another packet (docs/pssc-debug-failures-review.md).
RUNNER_RECORDS = ("step-start", "step-failed", "step-nudge", "limit-wait",
                  "commit-begin", "commit-end", "handoff")


def _appended(before, after):
    """(the journal lines added from outside the step, whether that is all the
    change). The journal is append-only: anything else is the model's."""
    if not before or not after or before[0] != "f" or after[0] != "f" or \
            not after[1].startswith(before[1]):
        return b"", False
    keep, clean = [], True
    for line in after[1][len(before[1]):].splitlines(keepends=True):
        try:
            rec = json.loads(line)
        except ValueError:
            rec = None
        if line.endswith(b"\n") and isinstance(rec, dict) and \
                rec.get("type") not in RUNNER_RECORDS and not schema.validate_journal_record(rec):
            keep.append(line)
        else:
            clean = False
    return b"".join(keep), clean


def _restore(pkt, snap):
    cur = _snapshot(pkt)
    J = "journal.jsonl"
    if J in snap and cur.get(J) != snap[J]:      # keep what wpk appended meanwhile
        snap = dict(snap, **{J: ("f", snap[J][1] + _appended(snap[J], cur.get(J))[0])})
    for rel in sorted(set(cur) - set(snap), reverse=True):
        _rmtree(os.path.join(pkt.path, rel))
    for rel in sorted(snap):
        if cur.get(rel) == snap[rel]:
            continue
        p = os.path.join(pkt.path, rel)
        kind, data = snap[rel]
        if os.path.lexists(p) and (kind != "d" or not os.path.isdir(p)):
            _rmtree(p)
        if kind == "d":
            os.makedirs(p, exist_ok=True)
        elif kind == "l":
            os.symlink(data, p)
        else:
            with open(p, "wb") as fp:
                fp.write(data)


# --- the step folder -----------------------------------------------------------

def _tree_files(root):
    out = {}
    if not os.path.isdir(root):
        return out
    for d, dirs, files in os.walk(root):
        for n in dirs + files:
            p = os.path.join(d, n)
            if os.path.islink(p) or os.path.isfile(p):
                out[os.path.relpath(p, root)] = p
    return out


def state_diff(old, new):
    """``diff -ruN old new`` in pure Python, with ``state/`` paths."""
    a, b = _tree_files(old), _tree_files(new)
    out = []
    for rel in sorted(set(a) | set(b)):
        def lines(m):
            p = m.get(rel)
            if p is None:
                return []
            if os.path.islink(p):
                return ["-> %s\n" % os.readlink(p)]
            with open(p, "rb") as fp:
                data = fp.read()
            try:
                return data.decode("utf-8").splitlines(keepends=True)
            except UnicodeDecodeError:
                return ["(binary, %d bytes)\n" % len(data)]
        la, lb = lines(a), lines(b)
        if la == lb:
            continue
        name = os.path.join("state", rel)
        for line in difflib.unified_diff(la, lb, "a/" + name, "b/" + name):
            out.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(out)


# --- commit ----------------------------------------------------------------------

def _follow_ups(pkt, n, project):
    """The committed memento's ``follow_ups:`` to the Inbox (docs/collaboration.md
    W8). Ids come from the packet and step, so a redone commit writes the same items."""
    try:
        from . import inbox, registry
        m, _ = frontmatter.load(pkt.memento_path)
        if isinstance(m, dict) and m.get("follow_ups"):
            inbox.follow_ups(registry.home(), pkt, m, project, step=n)
    except Exception:           # a proposal never stops a commit
        pass


def _apply(pkt, st, rec):
    """Steps 14-18 of the commit. Safe to redo after a crash at any point."""
    n, d = rec["step"], rec["decision"]
    meta, _ = pkt.load_status()
    pend_state = os.path.join(pkt.pending_dir, "state")
    source = pend_state if os.path.isdir(pend_state) else pkt.state_dir
    spawn.create_children(pkt, d["spawn"], source, meta["project"], d["model"], clock.now())

    if os.path.isdir(pend_state):
        if os.path.exists(pkt.state_dir) and os.path.exists(pkt.state_old_dir):
            shutil.rmtree(pkt.state_old_dir)
        if os.path.exists(pkt.state_dir):
            fsutil.rename(pkt.state_dir, pkt.state_old_dir)
        faults.point("after-state-swap-1")
        fsutil.rename(pend_state, pkt.state_dir)
    faults.point("after-state-swap-2")

    notes.consume(pkt, [x["id"] for x in d.get("notes") or ()])
    pend_memento = os.path.join(pkt.pending_dir, "memento.md")
    if os.path.exists(pend_memento):
        fsutil.rename(pend_memento, pkt.memento_path)
    faults.point("after-memento")

    meta, _ = pkt.load_status()
    if meta["step"] != n:
        _follow_ups(pkt, n, meta.get("project"))
        kids = list(meta["children"])
        kids += [e["wpid"] for e in d["spawn"] if e["wpid"] not in kids]
        meta.update(state=d["state"], step=n, attempts=0, children=kids,
                    resume_expr=d["resume_expr"], wake_at=d["wake_at"], model=d["model"],
                    reason=d["reason"], updated=_ts())
        if "children_seen" in d:    # what this step's prompt showed (docs/waiting-v1.md §4)
            meta["children_seen"] = d["children_seen"]
        if "waiting_on" in d:       # resume: wait ...
            meta.update(waiting_on=d["waiting_on"], wait_mode=d["wait_mode"])
        else:
            meta.pop("waiting_on", None)
            meta.pop("wait_mode", None)
        meta.pop("with_parent", None)
        t = _with_parent(pkt, d["state"])
        if t:
            meta["with_parent"] = t
        if d["state"] == "COMPLETED":   # the run stopped; unread until seen (mark_seen)
            meta["stopped"] = rec["t"]
        else:
            meta.pop("stopped", None)
        req = pause_request(pkt)
        paused = _pause_for(pkt, meta, req, n) if req is not None and (
            d["state"] in ("RUNNABLE", "SLEEPING") or req.get("take")) and \
            not taken_by(meta) else None            # asked for while this step ran
        if d.get("size"):           # for the next step only (docs/scheduler.md §5.2)
            meta["next_size"] = d["size"]
        else:
            meta.pop("next_size", None)
        if d.get("mem_mb"):         # from compute: (docs/step-compute-plan.md P5)
            meta["next_mem_mb"] = d["mem_mb"]
        else:
            meta.pop("next_mem_mb", None)
        body = d["summary"]
        if d.get("report"):         # the outcome leads, so ps and the board show it
            body = "%s\n\n%s" % (d["report"]["outcome"], body)
        pkt.save_status(meta, body)
        if paused:
            journal.append(pkt.journal_path, paused)
    if d.get("report"):
        shutil.copyfile(os.path.join(pkt.step_dir(n), report.NAME), pkt.report_path)
    if d.get("send"):
        from . import requests
        requests.queue(pkt, d["send"], pkt.state_dir, meta["project"])
    _decided(pkt, n, d)
    _drop_pause_request(pkt)        # done with: paused, or nothing left to pause
    faults.point("after-status")

    end = {"type": "commit-end", "t": _ts(), "step": n}
    try:
        with open(os.path.join(pkt.step_dir(n), "meta.json")) as fp:
            m = json.load(fp)
        for k in ("cost_usd", "tokens", "duration_s"):
            if m.get(k) is not None:
                end[k] = m[k]
    except (OSError, ValueError):
        pass
    journal.append(pkt.journal_path, end)
    faults.point("before-cleanup")
    _cleanup(pkt)
    _wake_parent(pkt)


def _with_parent(pkt, state):
    """Until when a stop is the parent packet's to look at (``upward.py``), or None."""
    from . import upward
    try:
        return upward.until(pkt, state)
    except Exception:           # noqa: BLE001 - then it is the owner's
        log.exception("whether the parent of %s looks first", pkt.wpid[:8])
        return None


def _decided(pkt, n, d):
    """Queue what the step decided about its sub-packets (``upward.py``)."""
    from . import upward
    try:
        with open(os.path.join(pkt.step_dir(n), "meta.json"), encoding="utf-8") as fp:
            started = json.load(fp).get("start")
    except (OSError, ValueError):
        started = None
    try:
        upward.queue(pkt, n, d, started)
    except Exception:           # noqa: BLE001 - the commit stands; the subs go to the owner
        log.exception("queueing what %s decided", pkt.wpid[:8])
    from . import rules
    try:
        rules.commit(pkt, n, d.get("rules"), started)
    except Exception:           # noqa: BLE001
        log.exception("keeping the rules %s drafted", pkt.wpid[:8])


def _wake_parent(pkt):
    """A stopped child wakes its sleeping parent (docs/waiting-v1.md §4). Never
    fails the child's commit: ``scheduler.due`` finds a missed wake."""
    try:
        r = waiting.wake_parent(pkt)
    except Exception:           # noqa: BLE001 - the commit is done; a wake is best-effort
        log.exception("waking the parent of %s", pkt.wpid[:8])
        return
    if r is not None and r.code != OK:
        log.info("parent of %s not woken: %s", pkt.wpid[:8], r.msg)


def _cleanup(pkt):
    _rmtree(pkt.state_old_dir)
    _rmtree(pkt.pending_dir)
    for n in os.listdir(pkt.path):
        if n.startswith(".tmp-"):        # an atomic_write cut short
            _rmtree(os.path.join(pkt.path, n))


# --- recovery --------------------------------------------------------------------

def _scan(records):
    """(unfinished commit-begin or None, unfinished step-start or None)."""
    begin, ended, start = None, set(), None
    for r in records:
        t = r.get("type")
        if t == "commit-begin":
            begin = r
        elif t == "commit-end":
            ended.add(r.get("step"))
            if start and start.get("step") == r.get("step"):
                start = None
        elif t == "step-start":
            start = r
        elif t == "step-failed":
            if start and (start.get("step"), start.get("attempt")) == \
                    (r.get("step"), r.get("attempt")):
                start = None
    if begin is not None and begin.get("step") in ended:
        begin = None
    return begin, start


PENDING_KEPT = ("summary.md", "memento.md")


def _keep_pending(pkt, dst):
    if not os.path.isdir(dst):
        return
    for name in PENDING_KEPT:
        src = os.path.join(pkt.pending_dir, name)
        if os.path.isfile(src):
            shutil.copyfile(src, os.path.join(dst, "pending-" + name))


def _last_attempt(pkt, n):
    """The prompt's "Last attempt" section for step ``n``, or "" if it has not failed.
    Runs are numbered by folder, so a failure before a resume counts too."""
    runs = pkt.failed_runs(n)
    if not runs:
        return ""
    whys = {k: "it did not finish" for k in runs}
    for r in journal.read(pkt.journal_path).records:
        k = r.get("run", r.get("attempt"))
        if r.get("type") == "step-failed" and r.get("step") == n and k in whys:
            whys[k] = r.get("why") or whys[k]
    last = runs[-1]
    d = pkt.step_dir(n, last)
    pending = []
    for name in PENDING_KEPT:
        text = fsutil.read_text(os.path.join(d, "pending-" + name)) if os.path.isfile(
            os.path.join(d, "pending-" + name)) else None
        if text and text.strip():
            pending.append((name, text))
    folders = [os.path.relpath(pkt.step_dir(n, k), pkt.path) for k in runs]
    return prompt.last_attempt_section(last, whys[last], os.path.join(d, "transcript.jsonl"),
                                       root=pkt.path, pending=pending,
                                       earlier=[(k, whys[k]) for k in runs[:-1]],
                                       folders=folders)


def _move_failed(pkt, n):
    """Move step ``n``'s folder to ``NNNN.failed-<run>``; returns the run."""
    r = pkt.next_run(n)
    sd = pkt.step_dir(n)
    if os.path.isdir(sd):
        fsutil.rename(sd, pkt.step_dir(n, r))
    return r


def _failed_meta(sd, n, a, why, start=None, limited=None):
    """Mark the failed attempt's meta.json with why; write one if the run left
    none (it did not finish, or never ran), so stats can count every attempt."""
    path = os.path.join(sd, "meta.json")
    try:
        with open(path, encoding="utf-8") as fp:
            m = json.load(fp)
    except (OSError, ValueError):
        if not os.path.isdir(sd):
            return
        start = start or {}
        m = {"step": n, "attempt": a, "start": start.get("t"), "end": _ts(),
             "model": start.get("model"),
             "session_id": start.get("session_id"), "cost_usd": None, "tokens": {}}
    m["failed"] = why
    if limited:
        m["limited"] = limited
    fsutil.atomic_write(path, json.dumps(m, indent=2) + "\n")


def _recover(pkt, st, lost=None):
    """Finish or clean up a crashed step. Returns a message, or None if there was nothing.

    ``lost``: the scheduler ended that attempt (Stop now, or the farm took the
    slot): it is recorded with ``counted: false`` and does not raise
    ``attempts`` (docs/scheduler-plan.md decision 3)."""
    begin, start = _scan(pkt.journal().records)
    if begin is not None:
        faults.at_step(begin["step"])
        _apply(pkt, st, begin)
        return "rolled forward the commit of step %d" % begin["step"]
    msg = None
    if start is not None:
        n, a = start["step"], start["attempt"]
        r = _move_failed(pkt, n)
        _keep_pending(pkt, pkt.step_dir(n, r))
        meta, body = pkt.load_status()
        if not lost and meta["step"] == n - 1 and meta["attempts"] < a:
            meta.update(attempts=a, updated=_ts())
            pkt.save_status(meta, body)
        rec = {"type": "step-failed", "t": _ts(), "step": n, "attempt": a, "run": r,
               "why": "attempt did not finish"}
        if lost:
            rec.update(why="attempt did not finish: %s" % lost, counted=False)
        _failed_meta(pkt.step_dir(n, r), n, a, rec["why"], start)
        journal.append(pkt.journal_path, rec)
        msg = "recorded step %d attempt %d as failed (it did not finish)" % (n, a)
        if lost:
            msg = "recorded step %d attempt %d as lost, not counted (%s)" % (n, a, lost)
    if os.path.lexists(pkt.pending_dir) or os.path.lexists(pkt.state_old_dir) or \
            any(n.startswith(".tmp-") for n in os.listdir(pkt.path)):
        _cleanup(pkt)
        msg = msg or "removed leftovers of an unfinished step"
    return msg


def _lease(pkt, st, n, a):
    lease = Lease(pkt.lease_path, n, a, st.step_timeout_s + LEASE_MARGIN_S)
    lease.acquire()
    if lease.broken is not None:
        b = lease.broken
        journal.append(pkt.journal_path, {
            "type": "note", "t": _ts(),
            "msg": "removed stale lease (host %s, pid %s, step %s, expires %s)" % (
                b.get("host"), b.get("pid"), b.get("step"), b.get("expires"))})
    return lease


def recover(target):
    try:
        pkt, st = _context(target)
        meta, _ = pkt.load_status()
    except (UsageError, OSError, frontmatter.FrontMatterError) as e:
        return Outcome(USAGE, str(e))
    try:
        lease = _lease(pkt, st, meta["step"] + 1, meta["attempts"] + 1)
    except LeaseHeld as e:
        return Outcome(LEASED, str(e))
    try:
        return Outcome(OK, _recover(pkt, st) or "nothing to recover")
    finally:
        lease.release()


# --- one step --------------------------------------------------------------------

def _set_failed(pkt, meta, body, reason):
    meta.update(state="FAILED", reason=reason, wake_at=None, updated=_ts())
    pkt.save_status(meta, body)
    _wake_parent(pkt)


def fail_stuck(pkt, reason, by=None):
    """RUNNABLE or SLEEPING to FAILED from outside a step: wpkd, when the
    packet's step jobs keep ending before ``wpk step`` could run the step
    (so no attempt was ever counted). Takes the lease."""
    try:
        meta, _ = pkt.load_status()
        lease = Lease(pkt.lease_path, meta["step"] + 1, 0, 60).acquire()
    except (OSError, frontmatter.FrontMatterError, KeyError, TypeError) as e:
        return Outcome(USAGE, str(e))
    except LeaseHeld as e:
        return Outcome(LEASED, str(e))
    try:
        meta, body = pkt.load_status()
        old = meta.get("state")
        if old not in ("RUNNABLE", "SLEEPING"):
            return Outcome(NOT_RUNNABLE, "%s: %s" % (pkt.wpid[:8], old))
        _set_failed(pkt, meta, body, reason)
        journal.append(pkt.journal_path, {"type": "admin", "t": _ts(), "op": "fail",
                                          "by": by or _who(), "from": old, "to": "FAILED",
                                          "reason": reason})
        return Outcome(OK, "%s: %s -> FAILED" % (pkt.wpid[:8], old))
    finally:
        lease.release()
        livecard.flush()


def _fail(pkt, st, n, a, why):
    """An attempt that did not commit: steps/NNNN.failed-<run>, attempts + 1.
    The ``.pending/`` files it left are kept there for the retry's prompt."""
    r = _move_failed(pkt, n)
    _keep_pending(pkt, pkt.step_dir(n, r))
    _failed_meta(pkt.step_dir(n, r), n, a, why)
    meta, body = pkt.load_status()
    meta.update(attempts=a, updated=_ts())
    if a >= st.max_attempts:
        meta.update(state="FAILED", wake_at=None,
                    reason="%d failed attempts at step %d; last: %s" % (a, n, why))
    pkt.save_status(meta, body)
    journal.append(pkt.journal_path, {"type": "step-failed", "t": _ts(), "step": n,
                                      "attempt": a, "run": r, "why": why})
    _rmtree(pkt.pending_dir)
    if a >= st.max_attempts:
        _wake_parent(pkt)
    tail = "; packet is now FAILED" if a >= st.max_attempts else ""
    return Outcome(FAILED, "step %d attempt %d failed: %s%s" % (n, a, why, tail))


def _limited(pkt, st, n, a, res, prof, kind="limit"):
    """A run the account's usage limit cut off: kept as ``NNNN.failed-<run>``
    like a failure but not counted, and the packet sleeps until the limit
    resets. The profile is held till then too, so the account's other packets
    wait instead of running into it (limits.py). ``kind="auth"``: the login was
    refused or expired; it backs off from a few minutes, since only a new login
    lifts it."""
    now = clock.now()
    tries = sum(1 for r in journal.read(pkt.journal_path).records
                if r.get("type") == "step-failed" and r.get("step") == n and r.get("limited")
                and (r.get("kind") or "limit") == kind)
    if kind == "auth":
        wake = limits.hold(prof.name, limits.wake_time(None, tries, now, limits.AUTH_BACKOFF_FIRST),
                           pkt.wpid, now, kind)
        why = "login refused or expired on %s: log in again, then wake the packet; " \
              "retries %s UTC (not counted as an attempt)" % (prof.name, wake.strftime("%H:%M"))
    else:
        until = res.limited_until or limits.reset_from_text(res.text or res.subtype, now)
        wake = limits.hold(prof.name, limits.wake_time(until, tries, now), pkt.wpid, now)
        why = "usage limit; resumes %s UTC (not counted as an attempt)" % wake.strftime("%H:%M")
    r = _move_failed(pkt, n)
    _keep_pending(pkt, pkt.step_dir(n, r))
    _failed_meta(pkt.step_dir(n, r), n, a, why, limited=_ts(wake))
    meta, body = pkt.load_status()
    meta.update(state="SLEEPING", wake_at=_ts(wake), reason=why, updated=_ts())
    pkt.save_status(meta, body)
    journal.append(pkt.journal_path, {"type": "step-failed", "t": _ts(), "step": n,
                                      "attempt": a, "run": r, "why": why, "counted": False,
                                      "limited": _ts(wake), "profile": prof.name, "kind": kind})
    _rmtree(pkt.pending_dir)
    return Outcome(NOT_RUNNABLE, "step %d attempt %d: %s" % (n, a, why))


def _hold(pkt, meta, body, n, prof, until, kind="limit"):
    """The profile is held for a usage limit: sleep until it lifts, without running."""
    why = "usage limit on %s; resumes %s UTC" % (prof.name, until.strftime("%H:%M"))
    if kind == "auth":
        why = "login refused or expired on %s: log in again, then wake the packet; " \
              "retries %s UTC" % (prof.name, until.strftime("%H:%M"))
    meta.update(state="SLEEPING", wake_at=_ts(until), reason=why, updated=_ts())
    pkt.save_status(meta, body)
    journal.append(pkt.journal_path, {"type": "limit-wait", "t": _ts(), "step": n,
                                      "until": _ts(until), "profile": prof.name, "kind": kind})
    return Outcome(NOT_RUNNABLE, "packet is SLEEPING: %s" % why)


def _acted_since(pkt, t):
    """Someone handed the packet off, woke or resumed it after ``t``."""
    from . import checkin
    for r in journal.read(pkt.journal_path).records:
        if r.get("type") in ("handoff", "admin") and r.get("op") not in ("pause", "take"):
            if checkin.automatic(r.get("by")):
                continue                # wpk's own wake says nothing about the login
            try:
                if t is None or schema.parse_timestamp(r.get("t")) > t:
                    return True
            except (TypeError, ValueError):
                continue
    return False


def _due(pkt, meta, now):
    if meta["state"] == "RUNNABLE":
        return True
    if meta["state"] == "SLEEPING" and meta.get("wake_at"):
        return (schema.parse_timestamp(meta["wake_at"]) <= now
                or waiting.wake_due(pkt, meta) or _hold_lifted(pkt, meta, now))
    return False


def held_reason(meta):
    """Asleep for a login or usage-limit hold (``_limited``, ``_hold``)."""
    return (meta.get("reason") or "").startswith(("login refused", "usage limit"))


def _hold_lifted(pkt, meta, now):
    """A packet asleep for a login or usage-limit hold whose hold has been
    released since (someone woke or handed off a packet on that profile)."""
    if not held_reason(meta):
        return False
    last = next((r for r in reversed(journal.read(pkt.journal_path).records)
                 if r.get("type") in ("step-failed", "limit-wait")), None)
    return bool(last and (last["type"] == "limit-wait" or last.get("limited"))
                and last.get("profile") and limits.hold_of(last["profile"], now) is None)


def _children(pkt, meta):
    out = []
    for w in meta.get("children") or ():
        try:
            m, b = Packet(os.path.join(os.path.dirname(pkt.path), w)).load_status()
        except (OSError, frontmatter.FrontMatterError):
            m, b = None, ""
        out.append((w, m, b))
    return out


_OPEN_ITEM = re.compile(r"^\s*[-*]\s+\[([ >+])\]\s*(\S+)")


def _open_items(path):
    """The open items of an outline (``[ ]``, ``[>]``, ``[+]``): the first word of
    each, at most five, then ``...``. Empty when there is no outline."""
    try:
        text = fsutil.read_text(path)
    except OSError:
        return []
    left = [m.group(2).rstrip(".:") for m in map(_OPEN_ITEM.match, text.splitlines()) if m]
    return left[:5] + (["..."] if len(left) > 5 else [])


def _requests_section(pkt):
    """The step prompt's "Requests" (docs/delegation.md §5); "" if it can't be read."""
    from . import requests
    try:
        return requests.section(pkt.wpid)
    except (OSError, KeyError, TypeError):
        return ""


def _jobs_section(pkt, n):
    """The step prompt's "Jobs" (longjobs.py); "" if they can't be read."""
    from . import longjobs
    try:
        return longjobs.section(pkt, n)
    except Exception:           # noqa: BLE001 - a step runs without it
        log.exception("the jobs of %s", pkt.wpid[:8])
        return ""


def _validate_pending(pkt, st=None):
    """(memento meta, problem message or None). ``st``: the project's settings,
    for the sizes its steps may ask for."""
    mpath = os.path.join(pkt.pending_dir, "memento.md")
    spath = os.path.join(pkt.pending_dir, "summary.md")
    if not os.path.isfile(mpath):
        return None, ".pending/memento.md was not written"
    try:
        mm, mbody = frontmatter.load(mpath)
    except (OSError, frontmatter.FrontMatterError) as e:
        return None, ".pending/memento.md: %s" % e
    probs = [p for p in schema.validate_memento(mm, mbody) if p.level == "error"]
    if probs:
        p = probs[0]
        return None, ".pending/memento.md: %s%s" % (p.field + ": " if p.field else "", p.msg)
    if mm.get("size") is not None and st is not None:
        sizes = allowed_sizes(st)
        if mm["size"] not in sizes:
            return None, ".pending/memento.md: size: %r is not one of this project's " \
                "sizes: %s" % (mm["size"], ", ".join(sizes) or "none")
    if not os.path.isfile(spath) or not fsutil.read_text(spath).strip():
        return None, ".pending/summary.md is missing or empty"
    if not os.path.isdir(os.path.join(pkt.pending_dir, "state")):
        return None, ".pending/state/ was removed"
    from . import requests              # it imports this module
    for q in questions.normalise(mm.get("ask")):
        if q.get("request"):
            try:
                requests.load_brief(os.path.join(pkt.pending_dir, "state"), q["request"])
            except requests.RequestError as e:
                return None, ".pending/memento.md: ask %s: %s" % (q["id"], e)
    if mm.get("send"):
        why = requests.may_send(pkt, mm["send"], os.path.join(pkt.pending_dir, "state"))
        if why:
            return None, ".pending/memento.md: send: %s" % why
    if mm.get("review") or mm.get("answer"):
        from . import upward
        why = upward.of_step(pkt, mm)
        if why:
            return None, ".pending/memento.md: %s: %s" % (
                "review" if mm.get("review") else "answer", why)
    if mm.get("rules"):
        from . import rules
        why = rules.of_step(pkt, mm["rules"])
        if why:
            return None, ".pending/memento.md: rules: %s" % why
    kind = clock.parse_resume(mm["resume"]).kind
    if kind == "done":
        from . import longjobs
        left = longjobs.unfinished(pkt)
        if left:
            return None, "resume: done, but these jobs have not ended: %s. Wait for them " \
                "(resume: wait jobs), or `wpk job cancel` them" % ", ".join(left)
        left = _open_items(os.path.join(pkt.pending_dir, "state", "outline.md"))
        if left:
            return None, "resume: done, but state/outline.md has open items: %s. " \
                "Use ask: if the next one needs the owner, resume: now if work can " \
                "go on, or mark them [-] with a reason" % ", ".join(left)
        from . import upward
        why = upward.unfinished(pkt, mm)
        if why:
            return None, "resume: done, but %s" % why
    if kind in ("done", "fail"):
        rpath = os.path.join(pkt.pending_dir, report.NAME)
        if not os.path.isfile(rpath):
            return None, ".pending/report.md was not written (it is required with " \
                "resume: %s)" % kind
        try:
            rm, rbody = frontmatter.load(rpath)
        except (OSError, frontmatter.FrontMatterError) as e:
            return None, ".pending/report.md: %s" % e
        probs = report.validate(rm, rbody, pkt.path, os.path.join(pkt.pending_dir, "state"))
        if probs:
            return None, ".pending/report.md: %s" % probs[0]
    return mm, None


def _carry_from(pkt, st, meta, n, a, now, limit, factor, asked=False):
    """The previous step's ``meta.json`` if this step should resume its session,
    or None to start fresh (context.md C4). ``asked``: a next-batch hand-off asked
    for it (dash-tasks.md §6.5), which skips the setting, the state and the
    cache checks; the model, harness and context limit still apply."""
    if a != 1 or n < 2 or not harness.get(st.harness).caps.resume:
        return None
    if not asked and (not st.carry_session or meta["state"] != "RUNNABLE"
                      or meta.get("resume_expr") != "now"):
        return None
    try:
        with open(os.path.join(pkt.step_dir(n - 1), "meta.json"), encoding="utf-8") as fp:
            prev = json.load(fp)
        end = schema.parse_timestamp(prev["end"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if prev.get("model") != meta["model"] or not prev.get("session_id") or \
            prev.get("harness", "claude") != st.harness or \
            prev.get("worker", "agent") != "agent":     # a studio session is not its chain
        return None
    ctx = prev.get("context") or {}
    peak, base = ctx.get("peak"), ctx.get("base")
    if not asked:
        if (now - end).total_seconds() > st.carry_ttl_s:
            return None
        if peak is None or base is None or peak >= factor * base:
            return None
    if limit > 0 and peak is not None and peak >= limit:
        return None
    return prev


def _context_meta(res, prev):
    """``meta.json``'s ``context``. ``base`` is the first call of the chain's fresh
    session, about its orientation cost O; carry-over stops at a multiple of it."""
    c = model.context_summary(res.context)
    if c is not None:
        c["base"] = (prev.get("context") or {}).get("base") if prev else c["first"]
        c["cache_breaks"], c["cache_rewrite"] = res.cache_breaks, res.cache_rewrite
    return c


def _step_cost(res, prev, chain_total=True):
    """This step's cost. Some harnesses (``Caps.cost_is_chain_total``) report the
    cost of the whole chain for a resumed session."""
    if res.cost_usd is None or prev is None or not chain_total:
        return res.cost_usd
    before = prev.get("session_cost_usd", prev.get("cost_usd")) or 0.0
    return round(max(0.0, res.cost_usd - before), 6)


def step(target, force=False, lost=None):
    """One step. ``lost``: why the scheduler ended this packet's last attempt;
    if that attempt is unfinished it is not counted (``wpk step --lost``)."""
    try:
        pkt, st = _context(target)
        meta, body = pkt.load_status()
    except (UsageError, OSError, frontmatter.FrontMatterError) as e:
        return Outcome(USAGE, str(e))
    try:
        lease = _lease(pkt, st, meta["step"] + 1, meta["attempts"] + 1)
    except LeaseHeld as e:
        return Outcome(LEASED, str(e))
    try:
        rec = _recover(pkt, st, lost)
        if rec and rec.startswith("rolled forward"):
            return Outcome(OK, rec)
        meta, body = pkt.load_status()
        req = pause_request(pkt)
        if req is not None:             # asked for while the last attempt ran
            if (meta["state"] in ("RUNNABLE", "SLEEPING") or req.get("take")) and \
                    not taken_by(meta):
                paused = _pause_for(pkt, meta, req, meta["step"])
                pkt.save_status(meta, body)
                journal.append(pkt.journal_path, paused)
                _drop_pause_request(pkt)
                return Outcome(NOT_RUNNABLE, "paused, as %s asked" % req.get("by", "someone"))
            _drop_pause_request(pkt)
        if taken_by(meta):
            return Outcome(NOT_RUNNABLE, "taken by %s" % meta["taken_by"])
        n, a = meta["step"] + 1, meta["attempts"] + 1
        lease.refresh(n, a)
        faults.at_step(n)
        if meta["state"] in ("RUNNABLE", "SLEEPING") and meta["attempts"] >= st.max_attempts:
            _set_failed(pkt, meta, body, "%d failed attempts at step %d" % (meta["attempts"], n))
            return Outcome(NOT_RUNNABLE, "packet is FAILED after %d attempts" % meta["attempts"])
        now = clock.now()
        if not force and not _due(pkt, meta, now):
            when = " until %s" % meta["wake_at"] if meta["state"] == "SLEEPING" else ""
            if meta["state"] == "NEEDS_INPUT":
                when = " (%s); answer with `wpk handoff -m`" % meta.get("reason")
            return Outcome(NOT_RUNNABLE, "packet is %s%s" % (meta["state"], when))
        try:
            prof = profiles.select(st.profiles, st.harness, meta["model"], st.profile)
        except profiles.ProfileError as e:
            return Outcome(USAGE, str(e))
        held = None if force else limits.hold_of(prof.name, now)
        if held and _acted_since(pkt, held["set"]):
            limits.release(prof.name)   # handed off or woken since: logged in, or the limit lifted
            held = None
        if held is not None:
            return _hold(pkt, meta, body, n, prof, held["until"], held["kind"])
        out = _run(pkt, st, meta, body, n, a, lease, now, prof)
        docs.after_step(pkt.path)       # stale Sphinx docs rebuild in the background
        return out
    finally:
        lease.release()
        _ide_owner(pkt)
        livecard.flush()


NUDGE = ("wpk: your turn ended, but the step is not finished: %s. Nothing you "
         "started in the background is still running for you, and its result "
         "will not arrive. Check what it left (its output file, `git status`), "
         "then write `.pending/summary.md` and `.pending/memento.md` now (and, with "
         "resume: done or fail, `.pending/report.md`, as the protocol says). If the "
         "work is not done, say so in the summary and give the exact next action "
         "in the memento, with `resume: now`.")
NUDGE_WAIT_S = 600          # wait this long for processes the first run left
NUDGE_TIMEOUT_MIN = 300     # the nudge always gets at least this long
NUDGE_BUDGET_MIN = 0.25     # ... and this much budget
TIME_WARN = 0.7             # ctxhook warns when this much of step_timeout has gone


def _model(pkt, st, h, spec, env, sd, lease, text, timeout_s, append=False):
    lease.start_refresher()
    if spec.resume_same or spec.resume_from:      # its sessions, after .work-packet -> .wpk
        from . import rename
        rename.session_dir_for(os.path.abspath(pkt.path), env)
    try:
        return model.run(h.command(spec), text, pkt.path, env, timeout_s,
                         os.path.join(sd, "transcript.jsonl"), os.path.join(sd, "stderr.log"),
                         h.parse, pid_path=os.path.join(sd, "model.pid"), append=append)
    finally:
        lease.stop_refresher()


def _route(h, env, res):
    """Which account and API host the run used (docs/harness.md): never the key."""
    url = env.get(h.base_url_var) if h.base_url_var else None
    return {"account": res.account or "unknown",
            "host": (urllib.parse.urlparse(url).hostname if url else None) or "default"}


def _meta(n, a, now, end, h, prof, meta, session, carried, res, prev, env):
    return {
        "step": n, "attempt": a, "start": _ts(now), "end": _ts(end), "harness": h.name,
        "profile": prof.id, "model": meta["model"],
        "session_id": res.session_id or session, "carried_from": carried,
        "exit_code": res.exit_code,
        "timed_out": res.timed_out, "is_error": res.is_error,
        "cost_usd": _step_cost(res, prev, h.caps.cost_is_chain_total),
        "session_cost_usd": res.cost_usd,
        "tokens": res.tokens, "context": _context_meta(res, prev),
        "duration_s": res.duration_s, "api_s": res.api_s, "quota": res.quota or None,
        "route": _route(h, env, res)}


def allowed_sizes(st):
    """The job sizes a step of this project may ask for (docs/scheduler.md §5.2)."""
    from .sched import config as sconfig
    try:
        cfg = sconfig.load()
    except registry.ConfigError:
        return []
    return sconfig.allowed_sizes(cfg, st.sizes)


def _size_list(st):
    from .sched import config as sconfig
    try:
        cfg = sconfig.load()
    except registry.ConfigError:
        return []
    return [sconfig.size(cfg, n) for n in sconfig.allowed_sizes(cfg, st.sizes)]


def _pick_compute(st, want, decision):
    """Turn a memento's ``compute:`` into the next step's size and memory. ``size:``,
    if it is there too, wins. The claim is kept in the journal with its reason."""
    from .sched import compute, config as sconfig
    decision["compute"] = dict(want)
    try:
        cfg = sconfig.load()
        name, mem = compute.pick(cfg, sconfig.allowed_sizes(cfg, st.sizes), want)
    except registry.ConfigError:
        return
    if name and not decision.get("size"):
        decision["size"] = name
    if mem:
        decision["mem_mb"] = mem


def _compute_section(pkt, meta):
    """What this step's job has, and how the last one used its own."""
    from .sched import compute, config as sconfig
    try:
        cfg, have = sconfig.load(), None
        if os.environ.get("WPK_CPUS", "").isdigit():      # set by the batch job (slurm.node_command)
            mem = os.environ.get("WPK_MEM_MB", "")
            have = (int(os.environ["WPK_CPUS"]), int(mem) if mem.isdigit() else 0)
        z = sconfig.size(cfg, meta.get("next_size") or "")
        claim = None
        for r in pkt.journal().records:
            if r.get("type") == "commit-begin":
                claim = (r.get("decision") or {}).get("compute")
        return prompt.compute_section(have, compute.load(pkt.wpid), claim=claim,
                                      asked=z.cpus if z else None, cap_mb=compute.mem_cap(cfg))
    except Exception:                   # noqa: BLE001: a step runs without it
        log.exception("the compute of %s", pkt.wpid[:8])
        return ""


def _larger_sizes(st):
    """Job sizes with more cores than any this project allows, for a cluster's jobs
    (a local step is not held to its size's cores)."""
    from .sched import config as sconfig
    try:
        cfg = sconfig.load()
    except registry.ConfigError:
        return []
    mine = sconfig.allowed_sizes(cfg, st.sizes)
    if cfg.get("backend", "local") == "local" or not mine:
        return []
    top = max(sconfig.size(cfg, n).cpus for n in mine)
    return [z for z in sconfig.sizes(cfg).values() if z.cpus > top]


def _check(pkt, st, snap, res):
    """(why the attempt cannot commit or None, the memento's meta)."""
    after = _snapshot(pkt)
    changed = sorted(k for k in set(snap) | set(after) if snap.get(k) != after.get(k))
    if changed == ["journal.jsonl"] and _appended(snap[changed[0]], after.get(changed[0]))[1]:
        changed = []                    # only wpk's own records, from outside the step
    if changed:
        _restore(pkt, snap)
        return "model wrote committed files: %s" % ", ".join(changed[:5]), None
    why = res.failure()
    if why:
        return why, None
    mm, why = _validate_pending(pkt, st)
    return why, mm


def _nudgeable(h, res, why):
    """The model ended its turn cleanly but left ``.pending/`` incomplete."""
    return (h.caps.resume and res.session_id is not None and res.failure() is None
            and why.startswith(".pending/"))


def _wait_for_leftovers(wpid, n, limit_s):
    """Let processes the step started (and left running) finish, up to ``limit_s``."""
    deadline = time.monotonic() + limit_s
    while time.monotonic() < deadline:
        found = procs.of_step(None, wpid, n)
        if not found or not found["count"]:
            return
        time.sleep(5)


def step_dirs(pkt):
    """The ``--add-dir`` directories of a step (and of the studio's agent): the
    ``identity/`` links, then ``work/`` entries that are links."""
    add_dirs = []
    if os.path.isdir(pkt.identity_dir):
        for name in sorted(os.listdir(pkt.identity_dir)):
            t = os.path.realpath(os.path.join(pkt.identity_dir, name))
            if os.path.isdir(t):
                add_dirs.append(t)
    return add_dirs + [d for d in workspace.linked_dirs(pkt) if d not in add_dirs]


def _deliver_mode(proj):
    """``[deliver] do`` of the project, or None."""
    from .tomlio import load_toml
    try:
        return (load_toml(os.path.join(proj, "project.toml")).get("deliver") or {}).get("do")
    except (OSError, ValueError):
        return None


LOCAL_DEV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts", "local-dev.md")


def _wider_notes(proj):
    """The step's notes from beyond the project (docs/agent-dispatch.md §4.2): wpk's
    defaults for an IVPM workspace, yours, its board's, and its delivery, general to
    specific."""
    from . import registry
    from .tomlio import load_toml
    out = []
    if os.path.isfile(os.path.join(layout.packet_folder(proj), "ivpm.yaml")) or \
            glob.glob(os.path.join(glob.escape(layout.runs_dir(proj)), "*", "work", "*",
                                   "ivpm.yaml")):
        out.append(("Local development (IVPM)", fsutil.read_text(LOCAL_DEV)))
    try:
        e = next((x for x in registry.entries() if os.path.realpath(x["path"])
                  == os.path.realpath(proj)), None)
        board = registry.board_of(e) if e else None
        out.append(("Your notes", registry.notes(None)))
        if board:
            out.append(("Board notes (%s)" % board, registry.notes(board)))
        if e:
            from . import funding
            out += funding.brief(e)
        d = load_toml(os.path.join(proj, "project.toml")).get("deliver") or {}
    except Exception:                   # noqa: BLE001  notes never stop a step
        return out
    if (load_toml(os.path.join(proj, "project.toml")).get("permissions") or {}).get("dispatch"):
        out.append(("Making packets", "This project lets its steps make new packets with "
                    "`wpk start` (one, or several with --recipes), overriding the protocol's "
                    "rule against it. Make only what the instruction asks for, with dir= or "
                    "the packet directory, and say in your report what you made."))
    if d.get("do"):
        out.append(("Delivery", "When this packet completes, wpk %s%s. Commit your work on "
                    "the branch checked out now; do not push, and do not switch branches."
                    % ({"push": "pushes this branch to origin",
                        "draft-pr": "pushes this branch and opens a draft pull request",
                        "pr": "pushes this branch and opens a pull request"}.get(d["do"],
                                                                                 d["do"]),
                       " once `%s` passes" % d["gate"] if d.get("gate") else "")))
    return out


def _run(pkt, st, meta, body, n, a, lease, now, prof):
    tz = clock.zone(st.tz)
    limit = profiles.value(st, prof, "step_context_tokens")
    factor = profiles.value(st, prof, "carry_factor")
    # 4. Prepare. The root is filled from the project root first (docs/setup.md §10).
    if pkt.wpid == st.root:
        try:
            workspace.prepare(pkt, st.project_dir, st.name, st.setup, first=meta["step"] == 0)
        except workspace.WorkspaceError as e:
            sd = pkt.step_dir(n)
            _rmtree(sd)
            os.makedirs(sd)
            fsutil.atomic_write(os.path.join(sd, "stderr.log"), "workspace: %s\n" % e)
            return _fail(pkt, st, n, a, "workspace: %s" % e)
    _rmtree(pkt.pending_dir)
    os.makedirs(pkt.pending_dir)
    shutil.copytree(pkt.state_dir, os.path.join(pkt.pending_dir, "state"), symlinks=True)
    sd = pkt.step_dir(n)
    _rmtree(sd)
    os.makedirs(sd)
    # 6. Prompt.
    _, instruction = pkt.load_memento()
    queued = notes.queued(pkt)
    if queued:
        notes.mark(sd, queued, "prompt", _ts(now))
    agent = fsutil.read_text(st.agent_md) if st.agent_md else None
    handoffs = journal.handoffs_since_commit(journal.read(pkt.journal_path).records)
    kids = _children(pkt, meta)
    if kids:
        fsutil.atomic_write(os.path.join(sd, "children.json"), json.dumps(waiting.snapshot(kids)))
    text = prompt.build(status=meta, last_summary=body, instruction=instruction, step=n,
                        attempt=a, max_attempts=st.max_attempts, now=now, tz=tz,
                        children=kids, agent_md=agent,
                        state_dir=pkt.state_dir,
                        handoffs=handoffs,
                        last_attempt=_last_attempt(pkt, n), notes=queued,
                        sizes=_size_list(st), more_sizes=_larger_sizes(st),
                        compute=_compute_section(pkt, meta),
                        requests=_requests_section(pkt) + _jobs_section(pkt, n),
                        wider_notes=_wider_notes(st.project_dir))
    fsutil.atomic_write(os.path.join(sd, "prompt.md"), text)
    # 7. step-start, then 5. snapshot (so the journal line is part of it).
    run_no = pkt.next_run(n)     # not the attempt: that restarts at 1 on a resume
    session = str(uuid.uuid5(uuid.UUID(meta["wpid"]), "%d:%d" % (n, run_no)))
    prev = _carry_from(pkt, st, meta, n, a, now, limit, factor,
                       asked=any(r.get("carry_session") for r in handoffs))
    carried = prev["session_id"] if prev else None
    start = {"type": "step-start", "t": _ts(now), "step": n, "attempt": a,
             "model": meta["model"], "session_id": session}
    if carried:
        start["carried_from"] = carried
    journal.append(pkt.journal_path, start)
    snap = _snapshot(pkt)
    # 8. The model.
    add_dirs = step_dirs(pkt)
    h = harness.get(st.harness)
    system = os.path.join(sd, "system.md")
    system_text = prompt.system(tz, h.name, prof.sizing)
    fsutil.atomic_write(system, system_text)
    if not h.caps.system_slot:      # no system prompt slot: the protocol leads the prompt
        text = system_text + "\n\n" + text
        fsutil.atomic_write(os.path.join(sd, "prompt.md"), text)
    spec = harness.StepSpec(
        model=meta["model"], session_id=session, permission_mode=st.permission_mode,
        allowed_tools=st.allowed_tools, budget_usd=st.step_budget_usd, add_dirs=add_dirs,
        system_file=system if h.caps.system_slot else None,
        context_limit=limit if h.caps.inject else 0,
        marker=os.path.join(sd, "ctxhook.fired"), resume_from=carried,
        notes=(notes.inbox(pkt), os.path.join(sd, notes.SEEN)) if h.caps.inject else None)
    env = dict(os.environ, WPK_WPID=meta["wpid"], WPK_STEP=str(n), WPK_ATTEMPT=str(a))
    env.pop("WPK_DELIVER", None)
    if layout.is_inside(st.project_dir):    # git must not find the repo it is kept in
        env["GIT_CEILING_DIRECTORIES"] = os.pathsep.join(filter(None, (
            os.path.dirname(os.path.realpath(st.project_dir)),
            env.get("GIT_CEILING_DIRECTORIES"))))
    dl = _deliver_mode(st.project_dir)
    if dl:                  # bghook.py refuses `git push` (docs/agent-dispatch.md §5.4)
        env["WPK_DELIVER"] = dl
    t0 = time.time()        # for ctxhook's time warning; the timeout is wall-clock too
    env.update(WPK_STARTED_AT="%.0f" % t0, WPK_DEADLINE="%.0f" % (t0 + st.step_timeout_s),
               WPK_WARN_AT="%.0f" % (t0 + TIME_WARN * st.step_timeout_s))
    env.update(h.env(spec))
    # the site's launch hooks (credentials, say), then the step hooks
    hookmod.prepare_env(h.name, "step", env, wpid=meta["wpid"],
                        project_dir=project_of(pkt.path), cwd=pkt.path)
    hooks = hookmod.Hooks(sd, meta["wpid"], n, a, h.name, meta["model"], env)
    hooks.start()       # after the harness env, so a hook can point the run elsewhere
    # DFM events go through this runner, not straight to wpkd (docs/dfm-relay-plan.md)
    from . import dfmrelay
    relay = dfmrelay.start(registry.home(), sd, meta["wpid"], n, a, run_no, env)
    try:
        run = functools.partial(_model, pkt, st, h, spec, env, sd, lease)
        res = run(text, st.step_timeout_s)
        end = clock.now()
        faults.point("after-model")
        meta_out = _meta(n, a, now, end, h, prof, meta, session, carried, res, prev, env)
        ext = hooks.finish(res)
        if ext:
            meta_out["ext"] = ext
        cost.settle(meta_out, prof.price, sd)
        fsutil.atomic_write(os.path.join(sd, "meta.json"), json.dumps(meta_out, indent=2) + "\n")
        why, mm = _check(pkt, st, snap, res)
        if why is not None and _nudgeable(h, res, why):
            # One more turn in the same session: the work is all in its context,
            # only the two files are missing (docs/experiments/dvs-enh-steps.md).
            journal.append(pkt.journal_path, {"type": "step-nudge", "t": _ts(), "step": n,
                                              "attempt": a, "why": why})
            snap = _snapshot(pkt)       # the journal line is part of it, as at step-start
            lease.start_refresher()
            try:
                _wait_for_leftovers(meta["wpid"], n, NUDGE_WAIT_S)
            finally:
                lease.stop_refresher()
            first = res
            nspec = dataclasses.replace(spec, resume_from=res.session_id, session_id=str(
                uuid.uuid5(uuid.UUID(meta["wpid"]), "%d:%d:nudge" % (n, run_no))),
                budget_usd=max(spec.budget_usd - (res.cost_usd or 0.0), NUDGE_BUDGET_MIN))
            run = functools.partial(_model, pkt, st, h, nspec, env, sd, lease)
            res = run(NUDGE % why, max(st.step_timeout_s - res.duration_s, NUDGE_TIMEOUT_MIN),
                      append=True)
            if not h.caps.cost_is_chain_total and None not in (res.cost_usd, first.cost_usd):
                res.cost_usd += first.cost_usd
            res.duration_s = round(first.duration_s + res.duration_s, 3)
            end = clock.now()
            meta_out = _meta(n, a, now, end, h, prof, meta, session, carried, res, prev, env)
            ext = hooks.finish(res)
            if ext:
                meta_out["ext"] = ext
            two = [x for x in (cost.priced(r.tokens, prof.price) for r in (first, res))
                   if x is not None]
            cost.settle(meta_out, prof.price, sd, priced_usd=round(sum(two), 6) if two else None)
            meta_out["nudged"] = why
            fsutil.atomic_write(os.path.join(sd, "meta.json"),
                                json.dumps(meta_out, indent=2) + "\n")
            why, mm = _check(pkt, st, snap, res)
    finally:
        hooks.stop()
        if relay is not None:
            relay.stop()
    if why is not None and res.limit_hit():
        return _limited(pkt, st, n, a, res, prof)
    if why is not None and res.auth_hit():
        return _limited(pkt, st, n, a, res, prof, kind="auth")
    if why is not None:
        return _fail(pkt, st, n, a, why)
    # 12. Resolve.
    try:
        state, wake = clock.resolve(mm["resume"], end, tz)
    except clock.ResumeError as e:
        return _fail(pkt, st, n, a, "resume: %s" % e)
    asked = questions.normalise(mm.get("ask"))
    ask = questions.summary(asked) if asked else None
    if ask:                         # the questions wait for a hand-off; resume is the record
        state, wake = "NEEDS_INPUT", None
    summary = fsutil.read_text(os.path.join(pkt.pending_dir, "summary.md"))
    pend_state = os.path.join(pkt.pending_dir, "state")
    fsutil.atomic_write(os.path.join(sd, "state.diff"), state_diff(pkt.state_dir, pend_state))
    shutil.copyfile(os.path.join(pkt.pending_dir, "memento.md"), os.path.join(sd, "result.md"))
    fsutil.atomic_write(os.path.join(sd, "summary.md"), summary)
    hd = workspace.heads(pkt)
    rep = None
    if state in ("COMPLETED", "FAILED") and not ask:
        rm, rbody = frontmatter.load(os.path.join(pkt.pending_dir, report.NAME))
        rep = report.stamp(rm, hd)
        fsutil.atomic_write(os.path.join(sd, report.NAME), frontmatter.dump(rep, rbody))
        report.snapshot(rep, pkt.path, pend_state, sd)
    decision = {
        "state": state, "resume_expr": " ".join(mm["resume"].split()),
        "wake_at": _ts(wake) if wake else None,
        "reason": ask if ask else mm.get("reason") if state == "FAILED" else None,
        "model": meta["model"], "summary": summary,
        "spawn": spawn.decision_entries(meta["wpid"], n, mm.get("spawn")),
    }
    rs = clock.parse_resume(mm["resume"])
    if rs.kind == "wait" and state == "SLEEPING":
        on, why = waiting.resolve(pkt, meta, rs.targets, decision["spawn"], pend_state)
        if why is not None:
            return _fail(pkt, st, n, a, "resume: %s" % why)
        decision.update(waiting_on=on, wait_mode=rs.mode)
    try:                            # the children this step's prompt showed
        with open(os.path.join(sd, "children.json")) as fp:
            decision["children_seen"] = json.load(fp)
    except (OSError, ValueError):
        pass
    if mm.get("size"):
        decision["size"] = mm["size"]
    if mm.get("compute"):
        _pick_compute(st, mm["compute"], decision)
    if mm.get("send"):
        decision["send"] = list(mm["send"])
    if mm.get("rules"):
        decision["rules"] = list(mm["rules"])
    if mm.get("review") or mm.get("answer"):
        from . import upward
        decision.update({k: list(mm[k]) for k in ("review", "answer") if mm.get(k)},
                        decided_at=upward.seen_at(pkt, mm.get("review"), mm.get("answer")))
    seen = notes.committed(sd, pkt)
    if seen:
        decision["notes"] = seen
    if rep is not None:
        decision["report"] = {"outcome": rep["outcome"].strip(),
                              "deliverables": [d["path"] for d in rep["deliverables"]]}
    if hd:
        decision["heads"] = hd
    # 13-18. Commit.
    rec = {"type": "commit-begin", "t": _ts(end), "step": n, "decision": decision}
    journal.append(pkt.journal_path, rec)
    faults.point("after-commit-begin")
    _apply(pkt, st, rec)
    return Outcome(OK, "step %d committed: %s%s%s" % (
        n, state, " until %s" % decision["wake_at"] if wake else "",
        ": %s" % ask if ask else ""))


# --- steps from outside the executor (docs/studio-plan.md P0.2) -------------------

def record_step(pkt, worker, summary, meta=None, files=None, notes_seen=None, state=None,
                prepare=None):
    """Record work done outside a model's step (``worker``: ``studio``) as the
    packet's next step, so the Steps tab, cost totals, ``history.db`` and
    ``wpk check`` see it like any other: ``steps/NNNN/`` with ``meta.json``
    (``meta`` plus step, attempt and ``worker``), ``summary.md``, ``result.md``
    (the memento, unchanged), an empty ``state.diff`` and ``files``
    ({name in the step folder: source path}); then step-start, commit-begin
    and ``_apply``, as a step commits. The memento, ``state/``, the wake time
    and (unless ``state``) the state are unchanged. ``notes_seen``: queued
    note ids the work dealt with; they are consumed. ``prepare(pkt)``, under the
    lease: ``{"memento": text, "state": {path under state/: text}}`` (either
    optional) to write as the step's changes; ``result.md`` and ``state.diff``
    show them (docs/session-checkpoint.md §3). Returns (Outcome, n). Takes the
    lease, so it never races a running step."""
    try:
        sm, body = pkt.load_status()
    except (OSError, frontmatter.FrontMatterError) as e:
        return Outcome(USAGE, str(e)), None
    n = sm["step"] + 1
    try:
        lease = Lease(pkt.lease_path, n, 1, 300).acquire()
    except LeaseHeld as e:
        return Outcome(LEASED, str(e)), None
    try:
        if _scan(pkt.journal().records) != (None, None):
            return Outcome(NOT_RUNNABLE, "%s: a step did not finish; `wpk recover` it "
                           "first" % pkt.wpid[:8]), None
        sm, body = pkt.load_status()
        n = sm["step"] + 1
        sd = pkt.step_dir(n)
        _rmtree(sd)
        os.makedirs(sd)
        for name, src in sorted((files or {}).items()):
            shutil.copyfile(src, os.path.join(sd, name))
        now = _ts()
        m = {"step": n, "attempt": 1, "worker": worker, "start": now, "end": now,
             "model": sm["model"], "cost_usd": None, "tokens": {}}
        m.update(meta or {})
        m.update(step=n, attempt=1, worker=worker)
        fsutil.atomic_write(os.path.join(sd, "meta.json"), json.dumps(m, indent=2) + "\n")
        change = (prepare(pkt) if prepare else None) or {}
        diff = []
        for rel, text in sorted((change.get("state") or {}).items()):
            path = os.path.join(pkt.state_dir, rel)
            old = fsutil.read_text(path) if os.path.isfile(path) else ""
            if text == old:
                continue
            name = os.path.join("state", rel)
            diff += [ln if ln.endswith("\n") else ln + "\n\\ No newline at end of file\n"
                     for ln in difflib.unified_diff(old.splitlines(keepends=True),
                                                    text.splitlines(keepends=True),
                                                    "a/" + name, "b/" + name)]
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fsutil.atomic_write(path, text)
        if change.get("memento") is not None:
            fsutil.atomic_write(pkt.memento_path, change["memento"])
        if os.path.isfile(pkt.memento_path):
            shutil.copyfile(pkt.memento_path, os.path.join(sd, "result.md"))
        fsutil.atomic_write(os.path.join(sd, "state.diff"), "".join(diff))
        fsutil.atomic_write(os.path.join(sd, "summary.md"), summary.rstrip() + "\n")
        decision = {
            "state": state or sm["state"], "resume_expr": sm.get("resume_expr"),
            "wake_at": sm.get("wake_at") if not state else None,
            "reason": sm.get("reason"), "model": sm["model"], "summary": summary.rstrip() + "\n",
            "spawn": [], "worker": worker,
        }
        for k in ("waiting_on", "wait_mode"):       # still waiting on what it was
            if k in sm and not state:
                decision[k] = sm[k]
        if "children_seen" in sm:
            decision["children_seen"] = sm["children_seen"]
        if sm.get("next_size"):
            decision["size"] = sm["next_size"]
        if sm.get("next_mem_mb"):
            decision["mem_mb"] = sm["next_mem_mb"]
        queued = {x["id"]: x for x in notes.queued(pkt)}
        seen = [dict(queued[i], how=worker) for i in notes_seen or () if i in queued]
        if seen:
            decision["notes"] = seen
        hd = workspace.heads(pkt)
        if hd:
            decision["heads"] = hd
        journal.append(pkt.journal_path, {"type": "step-start", "t": m["start"], "step": n,
                                          "attempt": 1, "model": sm["model"],
                                          "session_id": m.get("session_id"),
                                          "worker": worker})
        rec = {"type": "commit-begin", "t": _ts(), "step": n, "decision": decision}
        journal.append(pkt.journal_path, rec)
        faults.point("after-commit-begin")
        _apply(pkt, None, rec)
        return Outcome(OK, "step %d recorded (%s)" % (n, worker)), n
    finally:
        lease.release()
        livecard.flush()


# --- pause and resume ------------------------------------------------------------

def _who():
    import getpass
    import socket
    try:
        user = getpass.getuser()
    except (KeyError, OSError):
        user = "unknown"
    return "%s@%s" % (user, socket.gethostname())


CONTINUE_FROM = ("COMPLETED", "NEEDS_INPUT", "PAUSED", "FAILED")


def last_heads(records):
    """The work repo heads the last committed step recorded (``decision.heads``)."""
    for r in reversed(records):
        if r.get("type") == "commit-begin":
            return (r.get("decision") or {}).get("heads") or {}
    return {}


def batch_of(records):
    """The batch the packet is on: 1, plus one for each next-batch hand-off."""
    return 1 + sum(1 for r in records if r.get("type") == "handoff" and "instruction" in r)


def _archive_outline(pkt, batch):
    """``state/outline.md`` to ``state/history/outline-<batch>.md``; the new path or None."""
    src = os.path.join(pkt.state_dir, "outline.md")
    if not os.path.isfile(src):
        return None
    rel = os.path.join("history", "outline-%d.md" % batch)
    dst = os.path.join(pkt.state_dir, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    n = 1
    while os.path.exists(dst):           # a retried hand-off, or a hand-made file
        n += 1
        rel = os.path.join("history", "outline-%d.%d.md" % (batch, n))
        dst = os.path.join(pkt.state_dir, rel)
    os.rename(src, dst)
    return "state/" + rel


def _archive_report(pkt, batch):
    """``report.md`` to ``state/history/report-<batch>.md``; the new path or None."""
    if not os.path.isfile(pkt.report_path):
        return None
    rel = os.path.join("history", "report-%d.md" % batch)
    dst = os.path.join(pkt.state_dir, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    n = 1
    while os.path.exists(dst):
        n += 1
        rel = os.path.join("history", "report-%d.%d.md" % (batch, n))
        dst = os.path.join(pkt.state_dir, rel)
    os.rename(pkt.report_path, dst)
    return "state/" + rel


def admin(pkt, op, note=None, answers=None, by=None, instruction=None,
          archive_outline=None, carry_session=False, force=False, reason=None,
          stopped=False, defer=False, taken=(), via=None, preset=None, general=()):
    """``pause``: RUNNABLE or SLEEPING to PAUSED. ``wake``: SLEEPING to RUNNABLE
    (a note that should not wait, docs/interaction.md §6a). ``resume``: NEEDS_INPUT, PAUSED or
    FAILED to RUNNABLE. ``handoff``: the same as ``resume``, with an optional note
    for the next step (long-running.md §1); it records a ``handoff`` line, which
    the step prompt shows, instead of an ``admin`` line. ``answers`` maps question
    ids to text (docs/interaction.md §3); ``taken``: the ids answered by taking all
    the recommendations at once. ``via``, ``preset``: ``actions.answer``.

    ``continue``: the next batch of work (docs/dash-tasks.md §6). From
    ``COMPLETED`` too; ``instruction`` replaces the memento, the outline is
    archived (``archive_outline``, default: only from ``COMPLETED``), and the
    ``handoff`` record gets ``instruction`` and ``batch``. Work repos with
    uncommitted changes refuse it unless ``force``. ``carry_session``: the
    next step resumes the last step's session (§6.5). ``reason``: the pause's
    reason in ``status.md`` (default "by hand"; the scheduler's caps name theirs).
    ``stopped``: the pause ended the run without anyone (a budget or a limit),
    so it is recorded as ``stopped`` and listed until seen (``mark_seen``).
    ``defer`` (resume, wake, handoff, continue): wait while someone is working on
    the project (docs/collaboration.md §5.2, "after I leave"). Without it, the
    record says ``defer: false``: a person asked for it now, so the runner starts
    even while they are there.

    Takes the lease, so it never races a running step.
    """
    try:
        meta, body = pkt.load_status()
    except (OSError, frontmatter.FrontMatterError) as e:
        return Outcome(USAGE, str(e))
    try:
        lease = Lease(pkt.lease_path, meta["step"] + 1, 0, 60).acquire()
    except LeaseHeld as e:
        if op == "pause" and meta["state"] in ("RUNNABLE", "SLEEPING"):
            return request_pause(pkt, by, reason)   # a step runs: pause after it
        return Outcome(LEASED, str(e))
    try:
        meta, body = pkt.load_status()
        old = meta["state"]
        if taken_by(meta) and op != "pause":
            return Outcome(NOT_RUNNABLE, "%s is taken by %s; release it first" % (
                pkt.wpid[:8], meta["taken_by"]))
        if op in ("pause", "resume", "handoff", "continue") and not taking(pkt):
            _drop_pause_request(pkt)    # done now, or no longer wanted
        if op == "pause":
            if old not in ("RUNNABLE", "SLEEPING"):
                return Outcome(NOT_RUNNABLE, "%s is %s; nothing to pause" % (pkt.wpid[:8], old))
            meta.update(state="PAUSED", reason=reason or "by hand", wake_at=None)
            if stopped:
                meta["stopped"] = _ts()
        elif op == "wake":
            if old != "SLEEPING":
                return Outcome(NOT_RUNNABLE, "%s is %s; nothing to wake" % (pkt.wpid[:8], old))
            meta.update(state="RUNNABLE", wake_at=None)
        elif op in ("resume", "handoff", "continue"):
            allowed = CONTINUE_FROM if op == "continue" else ("NEEDS_INPUT", "PAUSED", "FAILED")
            if old not in allowed:
                return Outcome(NOT_RUNNABLE, "%s is %s; nothing to %s" % (pkt.wpid[:8], old, op))
            asked = meta.get("reason") if old == "NEEDS_INPUT" else None
            qs = questions.of_packet(pkt) if old == "NEEDS_INPUT" else []
            records = journal.read(pkt.journal_path).records
            extra = {}
            if op == "continue":
                text = (instruction or "").strip()
                if not text:
                    return Outcome(USAGE, "the next batch needs an instruction")
                if text.startswith("---"):
                    return Outcome(USAGE, "write the instruction without front matter")
                dirt = workspace.dirty(pkt)
                if dirt and not force:
                    return Outcome(USAGE, "uncommitted changes in %s: commit or stash them "
                                   "first, so the next step starts from a clean tree" % ", ".join(
                                       "work/%s (%d)" % (n, len(v)) for n, v in dirt.items()))
                batch = batch_of(records) + 1
                if archive_outline is None:
                    archive_outline = old == "COMPLETED"
                moved = _archive_outline(pkt, batch - 1) if archive_outline else None
                fsutil.atomic_write(pkt.memento_path, text + "\n")
                extra = {"batch": batch, "instruction": text}
                if moved:
                    extra["outline"] = moved
                if carry_session:
                    extra["carry_session"] = True
            rmoved = _archive_report(pkt, batch_of(records)) if old in (
                "COMPLETED", "FAILED") else None   # it no longer says where things stand
            if rmoved:
                extra["report"] = rmoved
            meta.update(state="RUNNABLE", reason=None, wake_at=None, attempts=0)
            meta.pop("stopped", None)
            meta.pop("with_parent", None)
            if meta.get("lifecycle") in ("done", "dropped"):
                extra["reopened"] = meta["lifecycle"]
            meta["lifecycle"] = "open"      # handed work is open work (collaboration.md §4.1)
        else:
            raise ValueError(op)
        meta["updated"] = _ts()
        pkt.save_status(meta, body)
        if op in ("handoff", "continue"):
            rec = {"type": "handoff", "t": _ts(), "by": by or _who(), "from": old,
                   "to": meta["state"], "defer": bool(defer)}
            rec.update(extra)
            hd = workspace.heads(pkt)
            if hd:
                rec["heads"] = hd
                since = workspace.commits_since(pkt, last_heads(records))
                if since:
                    rec["commits"] = since
            if asked:
                rec["asked"] = asked
            if qs:
                rec["questions"] = qs
            if answers:
                rec["answers"] = dict(answers)
            if taken:
                rec["taken"] = list(taken)
            if via:
                rec["via"] = via
            if preset is not None:
                rec["preset"] = list(preset)
            if general:
                rec["general"] = list(general)
            if note and note.strip():
                rec["note"] = note.strip()
        else:
            rec = {"type": "admin", "t": _ts(), "op": op, "by": by or _who(),
                   "from": old, "to": meta["state"]}
            if op in ("resume", "wake"):
                rec["defer"] = bool(defer)
        journal.append(pkt.journal_path, rec)
        if rec.get("reopened"):
            from . import transitions
            transitions.record(pkt, rec["reopened"], "open", rec["by"], note)
        out = Outcome(OK, "%s: %s -> %s" % (pkt.wpid[:8], old, meta["state"]))
    finally:
        lease.release()
        _ide_owner(pkt)
        livecard.flush()
    if op in ("resume", "handoff", "continue") and meta.get("parent") is None:
        n = _release_claim(pkt, by, defer)
        if n:
            out = Outcome(OK, "%s; and %d more packet%s you had claimed" % (
                out.msg, n, "" if n == 1 else "s"))
    return out


def _release_claim(root, by, defer):
    """Handing the root back hands back the rest of the project you claimed by
    opening it (``schema.REASON_CLAIMED``, docs/collaboration.md §5.1)."""
    from .project import project_of
    from .views import packets
    proj = project_of(root.path)
    if proj is None:
        return 0
    n = 0
    for _, p, m, _ in packets(proj, root.wpid):
        if p.wpid == root.wpid or m is None:
            continue
        if m.get("state") == "PAUSED" and m.get("reason") == schema.REASON_CLAIMED:
            if admin(p, "resume", by=by, defer=defer).code == OK:
                n += 1
    return n


MARKS = ("done", "reopen", "drop", "autonomy")


def mark(pkt, op, by=None, note=None, autonomy=None, review=None):
    """``_mark``, and for ``done`` and ``drop`` of a project's root, the packets kept in its
    folder too (docs/sub-packets.md §10): finished ones done, the rest dropped. Refused while
    a step runs in one."""
    inner = []
    if op in ("done", "drop"):
        from . import decisions, lineage
        e = decisions.entry_of(pkt)
        if e is not None and e["root"] == pkt.wpid:
            inner = [(x["name"], packet_of(x)) for x in lineage.inside(e)]
            for x in lineage.inside(e, deep=True):
                p = packet_of(x)
                try:
                    m = p.load_status()[0]
                except (OSError, frontmatter.FrontMatterError):
                    continue
                if _leased(p):
                    return Outcome(LEASED, "its sub-packet %s has a step running; try again when "
                                   "it ends, or pause it first" % x["name"])
                if taken_by(m):
                    return Outcome(NOT_RUNNABLE, "its sub-packet %s is taken by %s; release it "
                                   "first" % (x["name"], m["taken_by"]))
    out = _mark(pkt, op, by, note, autonomy, review)
    if out.code == OK and op in ("done", "drop", "reopen"):
        out = Outcome(OK, out.msg + _schedules_said(pkt, op))
    if out.code != OK or not inner:
        return out
    from .views import lifecycle
    did = []
    for name, p in inner:
        try:
            m = p.load_status()[0]
        except (OSError, frontmatter.FrontMatterError):
            continue
        if lifecycle(m) != "open":
            continue
        how = "done" if op == "done" and m["state"] == "COMPLETED" else "drop"
        got = mark(p, how, by="parent:" + e["name"], note="closed with %s" % e["name"])
        did.append("%s %s" % (name, {"done": "done", "drop": "dropped"}[how])
                   if got.code == OK else "%s not closed: %s" % (name, got.msg))
    return Outcome(OK, out.msg + "; with it: " + ", ".join(did)) if did else out


def _schedules_said(pkt, op):
    """What closing or reopening a project's root does to its schedules, to add to the
    outcome (docs/schedules.md); "" for none."""
    from . import schedules
    from .project import ProjectError, load_project, project_of
    try:
        proj = project_of(pkt.path)
        if not proj or load_project(proj).get("root") != pkt.wpid:
            return ""
        on = [d["name"] for d in schedules.load(proj) if not d.get("paused")]
    except (OSError, ProjectError, schedules.ScheduleError):
        return ""
    if not on:
        return ""
    return "; its schedule%s %s: %s" % ("" if len(on) == 1 else "s", (
        "goes on" if len(on) == 1 else "go on") if op == "reopen" else (
        "stops" if len(on) == 1 else "stop"), ", ".join(on))


def packet_of(entry):
    """An entry's root packet."""
    return Packet(layout.run_dir(entry["path"], entry["root"]))


def _leased(pkt):
    from . import lease
    try:
        lz = lease.read(pkt.lease_path)
    except (OSError, ValueError):
        return False
    return bool(lz) and not lease.is_stale(lz)


def _mark(pkt, op, by=None, note=None, autonomy=None, review=None):
    """A person's facts about the packet (docs/collaboration.md §4.1, §4.4):
    ``done`` and ``drop`` close it, ``reopen`` opens it again, ``autonomy`` sets
    how much the runner may do on its own (``autonomy``: manual, handoff or
    runner; ``review``: each, failure or never, for runner). Closing a packet
    the runner has (RUNNABLE or SLEEPING) parks it, so the runner leaves it.
    An ``admin`` journal record with ``op``; ``note``, if given, is kept in it.

    Takes the lease: while a step runs, it says so and changes nothing.
    """
    if op not in MARKS:
        raise ValueError(op)
    if op == "autonomy":
        if autonomy not in schema.AUTONOMIES:
            return Outcome(USAGE, "autonomy must be one of %s" % ", ".join(schema.AUTONOMIES))
        if review is not None and review not in schema.REVIEWS:
            return Outcome(USAGE, "review must be one of %s" % ", ".join(schema.REVIEWS))
    try:
        meta, body = pkt.load_status()
    except (OSError, frontmatter.FrontMatterError) as e:
        return Outcome(USAGE, str(e))
    try:
        lease = Lease(pkt.lease_path, meta["step"] + 1, 0, 60).acquire()
    except LeaseHeld:
        return Outcome(LEASED, "%s has a step running; try again when it ends, or pause "
                       "it first" % pkt.wpid[:8])
    try:
        meta, body = pkt.load_status()
        old = meta["state"]
        if taken_by(meta) and op in ("done", "drop"):
            return Outcome(NOT_RUNNABLE, "%s is taken by %s; release it first" % (
                pkt.wpid[:8], meta["taken_by"]))
        from .views import lifecycle
        was, before = lifecycle(meta), dict(meta)
        rec = {"type": "admin", "t": _ts(), "op": op, "by": by or _who(), "from": old}
        if op in ("done", "drop"):
            want = "done" if op == "done" else "dropped"
            if was == want:
                return Outcome(OK, "%s is already %s" % (pkt.wpid[:8], want))
            meta["lifecycle"] = want
            meta.pop("with_parent", None)
            if old in ("RUNNABLE", "SLEEPING"):
                if not taking(pkt):
                    _drop_pause_request(pkt)
                meta.update(state="PAUSED", reason=schema.REASON_DONE, wake_at=None)
            msg = "%s: %s" % (pkt.wpid[:8], want)
        elif op == "reopen":
            if was == "open":
                return Outcome(OK, "%s is open" % pkt.wpid[:8])
            meta["lifecycle"] = "open"
            msg = "%s: open again" % pkt.wpid[:8]
        else:
            meta["autonomy"] = autonomy
            if autonomy == "runner":
                meta["review"] = review or meta.get("review") or "each"
            else:
                meta.pop("review", None)
            rec["autonomy"] = autonomy
            if meta.get("review"):
                rec["review"] = meta["review"]
            msg = "%s: autonomy %s%s" % (pkt.wpid[:8], autonomy, " (review %s)" % meta[
                "review"] if meta.get("review") else "")
        meta["updated"] = _ts()
        pkt.save_status(meta, body)
        rec["to"] = meta["state"]
        if note and note.strip():
            rec["note"] = note.strip()
        journal.append(pkt.journal_path, rec)
        if op != "autonomy":
            from . import transitions
            transitions.record(pkt, was, lifecycle(meta), rec["by"], note, before)
        return Outcome(OK, msg)
    finally:
        lease.release()
        livecard.flush()


def request_pause(pkt, by=None, reason=None):
    """Pause ``pkt`` once its running step ends (docs/pause-v1.md): the commit
    makes it PAUSED instead of RUNNABLE or SLEEPING, and a step that would
    start pauses it instead. Needs no lease; asking twice keeps the first."""
    req = pause_request(pkt)
    if req is None:
        req = {"by": by or _who(), "t": _ts()}
        if reason and reason.strip():
            req["reason"] = reason.strip()
        fsutil.atomic_write(pkt.pause_path, json.dumps(req) + "\n")
    return Outcome(OK, "%s: pause requested: after the running step" % pkt.wpid[:8])


def pause_request(pkt):
    """The pending pause request of ``pkt`` ({by, t, reason?}), or None."""
    try:
        with open(pkt.pause_path) as fp:
            req = json.load(fp)
    except (OSError, ValueError):
        return None
    return req if isinstance(req, dict) else {}


def requeue(pkt, instruction, by=None):
    """Change what a queued packet (RUNNABLE or SLEEPING, no step running) starts
    from: its memento (docs/collaboration-plan.md G5). It takes the lease, as
    ``admin`` does, so it never races a step that is starting. State files are not
    touched."""
    text = (instruction or "").strip()
    if not text:
        return Outcome(USAGE, "the instruction is empty")
    if text.startswith("---"):
        return Outcome(USAGE, "write the instruction without front matter")
    try:
        meta, _ = pkt.load_status()
    except (OSError, frontmatter.FrontMatterError) as e:
        return Outcome(USAGE, str(e))
    try:
        lease = Lease(pkt.lease_path, meta["step"] + 1, 0, 60).acquire()
    except LeaseHeld as e:
        return Outcome(LEASED, "a step is starting or running (%s); send it a note" % e)
    try:
        meta, _ = pkt.load_status()
        if meta["state"] not in ("RUNNABLE", "SLEEPING"):
            return Outcome(NOT_RUNNABLE, "%s is %s, not queued" % (pkt.wpid[:8], meta["state"]))
        fsutil.atomic_write(pkt.memento_path, text + "\n")
        journal.append(pkt.journal_path, {"type": "admin", "op": "requeue", "t": _ts(),
                                          "by": by or _who()})
    finally:
        lease.release()
    return Outcome(OK, "%s: it will start from the new instruction" % pkt.wpid[:8])


def withdraw_pause(pkt):
    """Take back a pause request that has not happened yet."""
    if pause_request(pkt) is None:
        return Outcome(NOT_RUNNABLE, "%s: no pause was requested" % pkt.wpid[:8])
    _drop_pause_request(pkt)
    return Outcome(OK, "%s: will not pause" % pkt.wpid[:8])


def _drop_pause_request(pkt):
    try:
        os.unlink(pkt.pause_path)
    except FileNotFoundError:
        pass


# Reasons the views and hand-back match exactly: a request carrying one pauses
# with it as is, as a pause made at once would (a claim made mid-step stays a claim).
KEPT_REASONS = (schema.REASON_CLAIMED, schema.REASON_HELD, schema.REASON_DONE,
                schema.REASON_STUDIO)


def pause_reason(req, n=None):
    """The PAUSED reason for a pause request."""
    if req.get("reason") in KEPT_REASONS:
        return req["reason"]
    why = "paused by %s%s" % (req.get("by") or "someone",
                              " after step %d" % n if n is not None else "")
    return why + (": " + req["reason"] if req.get("reason") else "")


def _pause_for(pkt, meta, req, n):
    """Apply a pause request to ``meta``. Returns its ``admin`` record, which the
    caller appends once ``meta`` is saved. A take (``req["take"]``) also lands
    on a step that ended NEEDS_INPUT, COMPLETED or FAILED: only the owner changes."""
    old = meta["state"]
    if req.get("take"):
        return _take_meta(meta, req.get("by") or _who(), requested=req.get("t"))
    meta.update(state="PAUSED", reason=pause_reason(req, n), wake_at=None, updated=_ts())
    return {"type": "admin", "t": _ts(), "op": "pause", "by": req.get("by") or _who(),
            "from": old, "to": "PAUSED", "requested": req.get("t")}


# --- take and release (docs/studio-plan.md P0.1) ----------------------------------------
# v1 of the take: PAUSED with reason ``studio`` until the HELD state of long-running.md.
# ``taken_by`` in status.md names the owner; a taken packet that was not going to run
# (NEEDS_INPUT, COMPLETED, FAILED, PAUSED) keeps its state.

TAKE_REASON = schema.REASON_STUDIO
HELD_REASON = schema.REASON_HELD


def taken_by(meta):
    """Who has taken the packet (``status.md``), or None."""
    return meta.get("taken_by") or None


def _take_meta(meta, by, requested=None):
    old = meta["state"]
    t = _ts()
    if old in ("RUNNABLE", "SLEEPING"):
        meta.update(state="PAUSED", reason=TAKE_REASON, wake_at=None)
    meta.update(taken_by=by, taken=t, updated=t)
    rec = {"type": "admin", "t": t, "op": "take", "by": by, "from": old, "to": meta["state"]}
    if requested:
        rec["requested"] = requested
    return rec


def take(pkt, by=None):
    """Take ``pkt`` for ``by`` (the studio): the runner leaves it alone until
    ``release``. While a step runs, the take is a pause request that lands at
    its commit (``taking`` until then). Taking it again is a no-op for the
    owner and refused for anyone else."""
    by = by or _who()
    try:
        meta, body = pkt.load_status()
    except (OSError, frontmatter.FrontMatterError) as e:
        return Outcome(USAGE, str(e))
    if taken_by(meta):
        return _taken_again(pkt, meta, by)
    try:
        lease = Lease(pkt.lease_path, meta["step"] + 1, 0, 60).acquire()
    except LeaseHeld:
        req = pause_request(pkt)
        if req is not None and req.get("take") and req.get("by") != by:
            return Outcome(NOT_RUNNABLE, "%s: %s is taking it" % (pkt.wpid[:8], req.get("by")))
        fsutil.atomic_write(pkt.pause_path, json.dumps(
            {"by": by, "t": _ts(), "reason": TAKE_REASON, "take": True}) + "\n")
        return Outcome(OK, "%s: taking over after the running step" % pkt.wpid[:8])
    try:
        meta, body = pkt.load_status()
        if taken_by(meta):
            return _taken_again(pkt, meta, by)
        _drop_pause_request(pkt)    # a take is a pause too
        rec = _take_meta(meta, by)
        pkt.save_status(meta, body)
        journal.append(pkt.journal_path, rec)
        return Outcome(OK, "%s: taken by %s" % (pkt.wpid[:8], by))
    finally:
        lease.release()
        livecard.flush()


def _taken_again(pkt, meta, by):
    if meta["taken_by"] == by:
        return Outcome(OK, "%s: already taken by %s" % (pkt.wpid[:8], by))
    return Outcome(NOT_RUNNABLE, "%s: taken by %s" % (pkt.wpid[:8], meta["taken_by"]))


def taking(pkt):
    """Who is taking ``pkt`` after its running step, or None."""
    req = pause_request(pkt)
    return req.get("by") if req and req.get("take") else None


def release(pkt, how="resume", by=None, force=False):
    """Hand back a taken packet. ``resume``: one the take paused goes back to
    the runner. ``hold``: it stays PAUSED, reason ``held``. Either way a packet
    the take did not pause keeps its state. Only the owner releases, unless
    ``force``. A take still waiting for the step to end is withdrawn."""
    if how not in ("resume", "hold"):
        raise ValueError(how)
    by = by or _who()
    try:
        meta, body = pkt.load_status()
    except (OSError, frontmatter.FrontMatterError) as e:
        return Outcome(USAGE, str(e))
    if not taken_by(meta):
        if taking(pkt) in (by,) or (force and taking(pkt)):
            _drop_pause_request(pkt)
            return Outcome(OK, "%s: will not take it after all" % pkt.wpid[:8])
        return Outcome(NOT_RUNNABLE, "%s is not taken" % pkt.wpid[:8])
    if meta["taken_by"] != by and not force:
        return Outcome(NOT_RUNNABLE, "%s: taken by %s" % (pkt.wpid[:8], meta["taken_by"]))
    try:
        lease = Lease(pkt.lease_path, meta["step"] + 1, 0, 60).acquire()
    except LeaseHeld as e:
        return Outcome(LEASED, str(e))
    try:
        meta, body = pkt.load_status()
        if not taken_by(meta):
            return Outcome(NOT_RUNNABLE, "%s is not taken" % pkt.wpid[:8])
        old = meta["state"]
        ours = old == "PAUSED" and meta.get("reason") == TAKE_REASON
        if ours and how == "resume":
            meta.update(state="RUNNABLE", reason=None, attempts=0)
        elif ours:
            meta["reason"] = HELD_REASON
        meta.pop("taken_by", None)
        meta.pop("taken", None)
        meta["updated"] = _ts()
        pkt.save_status(meta, body)
        journal.append(pkt.journal_path, {"type": "admin", "t": _ts(), "op": "release",
                                          "by": by, "how": how, "from": old, "to": meta["state"]})
        return Outcome(OK, "%s: released: %s -> %s" % (pkt.wpid[:8], old, meta["state"]))
    finally:
        lease.release()
        _ide_owner(pkt)
        livecard.flush()


def mark_seen(pkt, by=None):
    """Someone looked at a packet whose run stopped (docs/overview-recent.md §2):
    ``seen`` in ``status.md`` and a ``seen`` record. Nothing to do when it is not
    stopped. Callers decide whether there is anything new to see (the board
    compares ``seen`` with the tree's last step too). Takes the lease, so never
    races a step."""
    try:
        meta, body = pkt.load_status()
    except (OSError, frontmatter.FrontMatterError) as e:
        return Outcome(USAGE, str(e))
    if not stopped(meta):
        return Outcome(OK, "%s: not stopped" % pkt.wpid[:8])
    try:
        lease = Lease(pkt.lease_path, meta["step"] + 1, 0, 60).acquire()
    except LeaseHeld as e:
        return Outcome(LEASED, str(e))
    try:
        meta, body = pkt.load_status()
        if not stopped(meta):
            return Outcome(OK, "%s: not stopped" % pkt.wpid[:8])
        t = _ts()
        meta["seen"] = t
        pkt.save_status(meta, body)
        journal.append(pkt.journal_path, {"type": "seen", "t": t, "by": by or _who()})
        return Outcome(OK, "%s: seen" % pkt.wpid[:8])
    finally:
        lease.release()
        livecard.flush()


def stopped(meta):
    """``status.md`` says the packet's run stopped (COMPLETED, or PAUSED by a limit)."""
    return bool(meta.get("stopped")) and meta.get("state") in ("COMPLETED", "PAUSED")


def unread(meta):
    """Stopped, and no one has looked since."""
    return stopped(meta) and not (meta.get("seen") and meta["seen"] >= meta["stopped"])


def _ide_owner(pkt):
    """Read-only in VS Code while the runner owns the packet (docs/vscode-plan.md
    §5). Only a packet someone opened has a workspace file; never fails a step."""
    from . import ide
    try:
        ide.set_owner(pkt)
    except Exception as e:          # noqa: BLE001: the editor's file is not the packet
        log.warning("%s: VS Code workspace not updated: %s", pkt.wpid[:8], e)
