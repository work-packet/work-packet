"""Requests: a packet hands work to another project's agent (docs/delegation.md).

The step writes a brief, ``state/requests/<id>.md``. Sending it (``send``)
gives it to the root packet of another project, a new one or a stopped one, or
records that the owner took it elsewhere. ``sync`` brings the result back:
when the delegate finishes, its outcome goes to the requester as a note.

The index, ``$WPK_HOME/requests/<requester wpid>--<id>.json``, says where
each request is: ``queued`` (a step sent it for an approved plan item: ``send_queued``),
``refused`` (it could not be sent; the requester was told), ``sending``, ``open``,
``delivering`` (the note is written, the
requester's ``request`` record is not), ``delivered``.
"""

import json
import logging
import os

from . import (clock, executor, frontmatter, fsutil, journal, layout, notes, registry, schema,
               waiting)
from .lease import Lease, LeaseHeld
from .packet import Packet
from .project import ProjectError, load_project, project_of

log = logging.getLogger(__name__)

DIR = "requests"                    # under state/, and under the runner home
BRIEF_FIELDS = ("title", "to", "repo", "item")   # item: the approved plan item it does
REPO_FIELDS = ("name", "from", "branch", "share")
FINISHED = ("COMPLETED", "FAILED")


class RequestError(Exception):
    pass


def _ts():
    return schema.format_timestamp(clock.now())


# --- the brief ------------------------------------------------------------------------

def brief_path(state_dir, rid):
    return os.path.join(state_dir, DIR, rid + ".md")


def validate(meta, body):
    """Problem messages for a brief."""
    out = []
    if not isinstance(meta, dict) or not meta:
        return ["no front matter: title and to are required"]
    for k in meta:
        if k not in BRIEF_FIELDS:
            out.append("%s: unknown key" % k)
    if not isinstance(meta.get("title"), str) or not meta["title"].strip():
        out.append("title: required, a one-line string")
    if not schema.is_name(meta.get("to")):
        out.append("to: required, a project name ([a-z0-9][a-z0-9_-]*)")
    if isinstance(meta.get("item"), (bool, list, dict)):
        out.append("item: the plan item's id, such as 2a")
    repos = meta.get("repo")
    if repos is not None:
        if not isinstance(repos, list) or not repos:
            out.append("repo: must be a list of {name, from}")
        else:
            for i, r in enumerate(repos):
                if not isinstance(r, dict) or not schema.is_name(r.get("name")) or \
                        not isinstance(r.get("from"), str) or not r["from"].strip():
                    out.append("repo[%d]: needs name and from" % i)
                    continue
                for k in r:
                    if k not in REPO_FIELDS:
                        out.append("repo[%d].%s: unknown key" % (i, k))
    if not (body or "").strip():
        out.append("the body is empty: it is the brief the other agent works from")
    return out


def load_brief(state_dir, rid):
    """(meta, body) of a valid brief; raises RequestError."""
    if not schema.is_name(rid):
        raise RequestError("%r is not a request id ([a-z0-9][a-z0-9_-]*)" % rid)
    path = brief_path(state_dir, rid)
    try:
        meta, body = frontmatter.load(path)
    except FileNotFoundError:
        raise RequestError("no brief state/%s/%s.md" % (DIR, rid)) from None
    except (OSError, frontmatter.FrontMatterError) as e:
        raise RequestError("state/%s/%s.md: %s" % (DIR, rid, e)) from None
    probs = validate(meta, body)
    if probs:
        raise RequestError("state/%s/%s.md: %s" % (DIR, rid, probs[0]))
    return meta, body


def instruction(meta, body, project, wpid):
    """The delegate's instruction: the brief, under a header that says who asked."""
    return ("# %s\n\nThis task is a request from packet %s of project %s. When it is "
            "finished, your completion report goes back to them, and they work from "
            "it without seeing anything else you did. So make the report's outcome and "
            "deliverables say exactly what changed and where: the repo, the branch and "
            "the commit, and how to check it.\n\nThey manage this work to the end: they check "
            "it, merge it, push it and close this packet, or send it back. So commit on your "
            "branch and finish. Do not push or merge, and do not ask the owner to: they take "
            "the commits from your work folder. Ask the owner only what the task itself leaves "
            "open.\n\n%s\n" % (
                meta["title"].strip(), wpid[:8], project, body.strip()))


# --- the index ------------------------------------------------------------------------

def index_dir(h=None):
    return os.path.join(h or registry.home(), DIR)


def _key(wpid, rid):
    return "%s--%s" % (wpid, rid)


def _ipath(wpid, rid, h=None):
    return os.path.join(index_dir(h), _key(wpid, rid) + ".json")


def get(wpid, rid, h=None):
    try:
        with open(_ipath(wpid, rid, h), encoding="utf-8") as fp:
            return json.load(fp)
    except (OSError, ValueError):
        return None


def _save(e, h=None):
    os.makedirs(index_dir(h), exist_ok=True)
    fsutil.atomic_write(_ipath(e["from"]["wpid"], e["id"], h), json.dumps(e, indent=1) + "\n")


def entries(h=None, wpid=None):
    """Every request in the index, oldest first; ``wpid``: one requester's
    (or one delegate's)."""
    out = []
    try:
        names = sorted(os.listdir(index_dir(h)))
    except OSError:
        return out
    for n in names:
        if not n.endswith(".json"):
            continue
        try:
            with open(os.path.join(index_dir(h), n), encoding="utf-8") as fp:
                e = json.load(fp)
        except (OSError, ValueError):
            continue
        if wpid is None or e["from"]["wpid"] == wpid or e["to"].get("wpid") == wpid:
            out.append(e)
    out.sort(key=lambda e: e.get("sent") or "")
    return out


# --- journals ---------------------------------------------------------------------------

def _record_locked(pkt, rec):
    """Append ``rec`` to the packet's journal under its lease. False if a step holds it."""
    try:
        meta, _ = pkt.load_status()
        lz = Lease(pkt.lease_path, meta["step"] + 1, 0, 60).acquire()
    except LeaseHeld:
        return False
    try:
        journal.append(pkt.journal_path, rec)
    finally:
        lz.release()
    return True


# --- sending ----------------------------------------------------------------------------

def _new_dir(proj, to, h=None):
    from . import registry
    e = next((x for x in registry.entries(h) if os.path.realpath(x["path"])
              == os.path.realpath(proj)), None)
    d = registry.packet_dir(registry.board_of(e) if e else None, to, h)
    return d or os.path.join(os.path.dirname(layout.packet_folder(proj)), to)


def _entry(proj, h=None):
    return next((x for x in registry.entries(h) if proj and os.path.realpath(x["path"])
                 == os.path.realpath(proj)), None)


def target(me, to, h=None):
    """Where a brief's ``to`` goes, for the requester's entry ``me``: ``(entry, name)``. A
    request is the requester's sub-packet, so ``to`` names one of those. A packet that is
    not, and happens to have the name, is left alone: ``(None, a free name)``."""
    from . import lineage
    if me is None:
        return registry.get(to, h), to
    subs = lineage.subs(me, h)
    for e in [x for x in subs if x["name"] == to] + [
            x for x in subs if x.get("within") == me["root"]
            and lineage.origin(x).get("called") == to]:
        return e, e["name"]
    name, n = to, 1
    while registry.get(name, h) is not None or \
            os.path.lexists(os.path.join(layout.subs_dir(me["path"]), name)):
        tail = "-" + to + ("-%d" % n if n > 1 else "")
        name = me["name"][:max(64 - len(tail), 1)] + tail
        name, n = name[-64:].lstrip("-_"), n + 1
    return None, name


def send(pkt, rid, to=None, path=None, external=None, by=None, h=None, force=False,
         auto=False):
    """Send request ``rid`` of the requester ``pkt`` (§4). Returns the index entry.
    A new packet is kept in the requester's folder and lives as long as it
    (docs/sub-packets.md §10). ``to``: the owner names another packet, which may be
    any; ``path``: the owner wants a packet of its own, there.
    ``force``: an existing project takes it even with uncommitted changes in its
    work repos (they stay as they are for its next step). ``auto``: ``send_queued``."""
    from . import actions, project
    by = by or executor._who()
    meta, body = load_brief(pkt.state_dir, rid)
    old = get(pkt.wpid, rid, h)
    if old and old["state"] not in ("sending", "queued", "refused"):
        raise RequestError("request %s was already sent (%s, %s)" % (
            rid, old["state"], _where(old)))
    proj = project_of(pkt.path)
    if proj is None:
        raise RequestError("%s is not in a project" % pkt.path)
    pname = load_project(proj)["name"]
    me, named = _entry(proj, h), to
    to = called = to or meta["to"]
    if not external and not schema.is_name(to):
        raise RequestError("%r is not a project name" % to)
    ent = None
    if not external:
        ent = registry.get(to, h) if named or path else None
        if ent is None:
            ent, to = target(me, to, h)
    e = {"id": rid, "title": meta["title"].strip(),
         "from": {"project": pname, "wpid": pkt.wpid, "path": pkt.path},
         "to": {"external": external} if external else {"project": to},
         "sent": _ts(), "by": by, "state": "sending"}
    if not external:
        e["managed"] = True             # the requester closes it (upward.py)
    if auto:
        e["auto"] = True
    _save(e, h)
    if not external:
        text = instruction(meta, body, pname, pkt.wpid)
        if ent is not None:
            root = Packet(layout.run_dir(ent["path"], ent["root"]))
            try:
                st, _ = root.load_status()
            except (OSError, frontmatter.FrontMatterError) as ex:
                raise RequestError("%s: %s" % (to, ex)) from None
            if st["state"] not in executor.CONTINUE_FROM:
                raise RequestError("project %s is %s: send the request when it stops, or "
                                   "name a new project with --to" % (to, st["state"]))
            out = actions.continue_(root, text, note="A request from %s (%s)." % (
                pname, pkt.wpid[:8]), by=by, force=force)
            if out.code != executor.OK:
                raise RequestError("project %s: %s%s" % (to, out.msg, "" if force or
                                   "uncommitted" not in out.msg else
                                   " (to send it anyway: --force, or the dash's box)"))
            created = False
        else:
            # Kept in the requester's own .wpk/ (docs/sub-packets.md §10), on its board: that
            # board's notes are its rules too. No depth or count limit here: the owner said
            # yes to this one. An unregistered requester's goes beside its folder.
            inside = me is not None and not path
            dest = os.path.abspath(path) if path else \
                os.path.join(layout.subs_dir(proj), to) if inside else _new_dir(proj, to, h)
            extra = {"origin": {"by": "packet:%s" % pkt.wpid,
                                "parent": load_project(proj)["root"]}}
            if called != to:
                extra["origin"]["called"] = called      # what its requester's briefs call it
            if meta.get("repo"):
                extra["setup"] = {"repo": [dict(r) for r in meta["repo"]]}
            try:
                plan = project.new(to, text, path=dest, paused=True, h=h, extra=extra,
                                   within=me["root"] if inside else None)
            except (ProjectError, OSError) as ex:
                raise RequestError("new project %s: %s" % (to, ex)) from None
            if me is not None:
                registry.move(plan.name, registry.board_of(
                    me, [b["name"] for b in registry.boards(h)]), h)
            root = Packet(layout.run_dir(plan.path, plan.root))
            _start(plan.path, root, pname, by)
            created = True
        batch = executor.batch_of(journal.read(root.journal_path).records)
        e["to"].update(wpid=root.wpid, path=root.path, batch=batch, created=created)
        journal.append(root.journal_path, {
            "type": "request", "t": _ts(), "op": "received", "id": rid, "by": by,
            "from": {"project": pname, "wpid": pkt.wpid}, "title": e["title"]})
    if not _record_sent(pkt, e):
        if auto:                        # the work is out; the record follows (``sync``)
            e.update(state="open", unrecorded=True)
            _save(e, h)
            return e
        raise RequestError("a step of %s is running; send the request when it ends"
                           % pkt.wpid[:8])
    e["state"] = "open"
    _save(e, h)
    return e


def _record_sent(pkt, e):
    return _record_locked(pkt, {"type": "request", "t": _ts(), "op": "sent", "id": e["id"],
                                "by": e["by"], "title": e["title"],
                                "to": {k: v for k, v in e["to"].items() if k != "path"}})


# --- requests an approved plan names (docs/sub-packets.md §3) ------------------------------

AUTO_BY = "approved plan"


def may_send(pkt, rids, state_dir, h=None):
    """Why a step may not send ``rids`` without asking, or None: each brief's ``item``
    must be one the owner's yes named, for that packet and those repos, and the
    family must be within its limits."""
    from . import checkin, lineage, questions
    ok = questions.approved(journal.read(pkt.journal_path).records)
    for rid in rids:
        try:
            meta, _ = load_brief(state_dir, rid)
        except RequestError as ex:
            return str(ex)
        old = get(pkt.wpid, rid, h)
        if old and old["state"] not in ("refused",):
            return "%s was already sent (%s)" % (rid, old["state"])
        item = str(meta.get("item") or "").strip()
        if not item:
            return "%s: its brief has no `item:`, the approved plan item it does" % rid
        if (item, meta["to"]) not in ok:
            return "%s: the owner has not approved item %s for packet %s; ask, with " \
                "`plan:` or `request:` in the question" % (rid, item, meta["to"])
        new = [r["from"] for r in meta.get("repo") or () if r["from"].strip()
               not in ok[(item, meta["to"])]]
        if new:
            return "%s: the owner's approval of item %s does not name the repo %s; ask" % (
                rid, item, ", ".join(new))
    proj = project_of(pkt.path)
    e = _entry(proj, h)
    if e is None:
        return "this packet is not registered"
    why = lineage.refusal(e, len(rids), h=h) or checkin.over(e, h=h)
    return why and why + "; ask the owner"


def queue(pkt, rids, state_dir, project, h=None):
    """At a commit: the step's ``send:``. Safe to repeat."""
    for rid in rids:
        old = get(pkt.wpid, rid, h)
        if old and old["state"] != "refused":
            continue
        meta, _ = load_brief(state_dir, rid)
        _save({"id": rid, "title": meta["title"].strip(), "auto": True, "state": "queued",
               "from": {"project": project, "wpid": pkt.wpid, "path": pkt.path},
               "to": {"project": meta["to"]}, "sent": _ts(), "by": AUTO_BY}, h)


def start_queued(h=None, background=False):
    """``send_queued`` when there is something to send."""
    if not any(e.get("auto") and e["state"] in ("queued", "sending") for e in entries(h)):
        return None
    if not background:
        return send_queued(h)
    import threading
    t = threading.Thread(target=send_queued, args=(h,), name="wpk-requests", daemon=True)
    t.start()
    return t


def send_queued(h=None):
    """Send what ``queue`` left, one sender at a time. One whose packet is still busy
    waits; one that can't be sent goes back to the requester as a note."""
    try:
        lock = fsutil.FileLock(os.path.join(index_dir(h), ".sending"), blocking=False)
    except BlockingIOError:
        return
    with lock:
        for e in entries(h):
            if not e.get("auto") or e["state"] not in ("queued", "sending"):
                continue
            pkt = Packet(e["from"]["path"])
            try:
                if e["state"] == "sending":     # its sender died: nobody else holds the lock
                    raise RequestError("sending it stopped part-way; look at packet %s before "
                                       "sending it again" % e["to"].get("project"))
                if _busy(pkt, e["to"]["project"], h):
                    continue
                send(pkt, e["id"], by=AUTO_BY, h=h, auto=True)
            except Exception as ex:             # noqa: BLE001 - the requester must hear of it
                log.warning("request %s of %s not sent: %s", e["id"], pkt.wpid[:8], ex)
                e.update(state="refused", reason=str(ex))
                _save(e, h)
                try:
                    notes.add(pkt, "Request `%s` (%s) could not be sent to %s: %s" % (
                        e["id"], e["title"], e["to"].get("project"), ex), "wpk",
                        kind="result", src=e["to"].get("project"), urgent=True)
                except (OSError, ValueError):
                    log.exception("telling %s", pkt.wpid[:8])


def _busy(pkt, name, h=None):
    ent, _ = target(_entry(project_of(pkt.path), h), name, h)
    if ent is None:
        return False
    try:
        st, _ = Packet(layout.run_dir(ent["path"], ent["root"])).load_status()
    except (OSError, frontmatter.FrontMatterError):
        return False
    return st["state"] in ("RUNNABLE", "SLEEPING")


def _start(proj, root, pname, by):
    """Set up a new delegate project and start it (docs/waiting-v1.md §5.1): the
    owner read the brief to say yes. Runs the safe setup fixes (the clones
    ``wpk doctor --fix`` would run); it stays PAUSED, naming what is missing,
    only when they leave something missing."""
    from . import setup
    name = proj
    try:
        tg = setup.target(proj)
        name = tg.name
        checks = setup.readiness(tg, tools=False)
        for c in setup.missing(checks):
            if c.safe:
                for f in c.fix:
                    if setup.run_fix(f).returncode:
                        break
        left = setup.missing(setup.readiness(tg, tools=False))
    except setup.SetupError as ex:
        left = [setup.Check("setup", "project", "missing", str(ex))]
    st, sbody = root.load_status()
    if left:
        st["reason"] = "a request from %s, not started: %s; fix with `wpk doctor %s " \
            "--fix`, then hand it off" % (pname, "; ".join(c.title for c in left), name)
        root.save_status(st, sbody)
        return False
    st["reason"] = "a request from %s" % pname    # PAUSED needs one until the resume
    root.save_status(st, sbody)
    out = executor.admin(root, "resume", by=by)
    return out.code == executor.OK


def _where(e):
    t = e["to"]
    if "external" in t:
        return "outside wpk: %s" % t["external"]
    return "project %s%s" % (t["project"], ", packet %s" % t["wpid"][:8] if t.get("wpid") else "")


# --- the result -------------------------------------------------------------------------

def _consumed(pkt, nid):
    """Whether a committed step already took the note ``nid`` out of the mailbox."""
    for r in journal.read(pkt.journal_path).records:
        if r.get("type") == "commit-begin":
            if any(isinstance(n, dict) and n.get("id") == nid
                   for n in (r.get("decision") or {}).get("notes") or ()):
                return True
    return False


def _result_text(e, state, rep):
    t = e["to"]
    lines = ["Request `%s` (%s) came back from project %s (packet %s): %s." % (
        e["id"], e["title"], t["project"], t["wpid"][:8], state)]
    if rep is None:
        lines.append("It wrote no completion report.")
    else:
        rm, _ = rep
        lines.append("Outcome: %s" % " ".join(str(rm.get("outcome") or "").split()))
        ds = rm.get("deliverables") or ()
        if ds:
            lines.append("Deliverables:")
            lines += ["- %s: %s" % (os.path.join(t["path"], d.get("path", "")), d.get("what", ""))
                      for d in ds if isinstance(d, dict)]
        lines.append("The whole report: %s" % os.path.join(t["path"], "report.md"))
    work = os.path.join(t["path"], "work")
    if os.path.isdir(work):
        lines.append("Its work repos: %s" % ", ".join(
            os.path.join(work, n) for n in sorted(os.listdir(work))))
    lines.append("Before relying on it, run the check under \"Done when\" in "
                 "state/requests/%s.md." % e["id"])
    if e.get("managed"):
        lines.append("Landing it and closing that packet are yours: see \"Requests\".")
    return "\n".join(lines)


def deliver(e, text, outcome, by, h=None):
    """Bring a result back to the requester (§5). True once the request is delivered;
    False if its journal record must wait for a running step to end."""
    pkt = Packet(e["from"]["path"])
    if not os.path.isfile(pkt.status_path):
        raise RequestError("the requester %s is gone" % pkt.path)
    if not e.get("note"):
        e.update(note="%s-req-%s" % (clock.now().strftime("%Y%m%dT%H%M%S"), e["id"]),
                 state="delivering", outcome=outcome, result=text)
        _save(e, h)
    nid = e["note"]
    if not os.path.exists(os.path.join(notes.inbox(pkt), nid + ".json")) and \
            not _consumed(pkt, nid):
        notes.add(pkt, e.get("result") or text, by, nid=nid, kind="result",
                  src=e["to"].get("project"), urgent=(e.get("outcome") or outcome) in (
                      "failed", "done", "dropped"))        # the last two: transitions.py
    try:
        m = pkt.load_status()[0]
        # A packet asleep for a usage limit wakes by itself: a wake would lift the hold.
        on = m.get("waiting_on")
        if m["state"] == "SLEEPING" and not executor.held_reason(m) and (
                on is None or "request:%s" % e["id"] not in on or waiting.satisfied(pkt, m)):
            executor.admin(pkt, "wake", by=by)
    except (OSError, frontmatter.FrontMatterError):
        pass
    done = any(r.get("type") == "request" and r.get("op") == "done" and r.get("id") == e["id"]
               and r.get("note") == nid for r in journal.read(pkt.journal_path).records)
    if not done and not _record_locked(pkt, {
            "type": "request", "t": _ts(), "op": "done", "id": e["id"], "by": by,
            "outcome": e.get("outcome") or outcome, "note": nid}):
        return False
    e.update(state="delivered", delivered=_ts())
    _save(e, h)
    return True


def sent_back(wpid, to, h=None):
    """``wpid`` returned the work of the packet ``to`` (upward.py): its request for it is out
    again, so a ``wait`` on it waits, and the next result answers it."""
    batch = executor.batch_of(journal.read(to.journal_path).records)
    for e in entries(h, wpid=wpid):
        if (e.get("to") or {}).get("wpid") == to.wpid and e["state"] in ("delivering", "delivered") \
                and e["to"].get("batch", 1) == batch - 1:
            for k in ("note", "outcome", "result", "delivered"):
                e.pop(k, None)
            e["to"]["batch"] = batch
            e.update(state="open", returned=e.get("returned", 0) + 1)
            _save(e, h)


def finished(e):
    """(state, report) when the delegate packet finished the request's batch, else None."""
    t = e["to"]
    if "wpid" not in t:
        return None
    pkt = Packet(t["path"])
    try:
        st, _ = pkt.load_status()
    except (OSError, frontmatter.FrontMatterError):
        return None
    if st["state"] not in FINISHED:
        return None
    if executor.batch_of(journal.read(pkt.journal_path).records) != t.get("batch", 1):
        return None
    from . import report
    return st["state"], report.of_packet(pkt)


def sync(h=None, by="wpk"):
    """Deliver every finished request; returns [(entry, message)] for what moved."""
    out = []
    for e in entries(h):
        if e["state"] not in ("open", "delivering"):
            continue
        if e.get("unrecorded"):
            try:
                if _record_sent(Packet(e["from"]["path"]), e):
                    del e["unrecorded"]
                    _save(e, h)
            except (OSError, frontmatter.FrontMatterError):
                pass
        try:
            if e["state"] == "open":
                f = finished(e)
                if f is None:
                    continue
                state, rep = f
                ok = deliver(e, _result_text(e, state, rep), state.lower(), by, h)
            else:
                ok = deliver(e, None, None, by, h)
        except (RequestError, OSError) as ex:
            out.append((e, "not delivered: %s" % ex))
            continue
        out.append((e, "delivered to %s" % e["from"]["wpid"][:8] if ok else
                    "note sent; the record waits for %s's step to end" % e["from"]["wpid"][:8]))
    return out


def done(pkt, rid, text, by=None, h=None):
    """Deliver a result by hand: an external request's, or an override."""
    by = by or executor._who()
    e = get(pkt.wpid, rid, h)
    if e is None:
        raise RequestError("%s has no request %s" % (pkt.wpid[:8], rid))
    if e["state"] == "delivered":
        raise RequestError("request %s was already delivered (%s)" % (rid, e.get("delivered")))
    text = (text or "").strip()
    if not text:
        raise RequestError("give the result with -m or --note-file")
    if e.get("note") and e["state"] == "delivering":
        return deliver(e, None, None, by, h)
    return deliver(e, "Request `%s` (%s), %s, came back from %s:\n%s" % (
        rid, e["title"], _where(e), by, text), "by hand", by, h)


def cancel(pkt, rid, reason=None, by=None, h=None):
    """Withdraw request ``rid`` (docs/waiting-v1.md §5.4): the entry becomes
    ``cancelled``. A delegate that never ran a step is paused with the reason, so
    it never starts; one that has run is left to its owner. Returns
    (entry, what happened to the delegate)."""
    by = by or executor._who()
    e = get(pkt.wpid, rid, h)
    if e is None:
        raise RequestError("%s has no request %s" % (pkt.wpid[:8], rid))
    if e["state"] not in ("sending", "open", "queued", "refused"):
        raise RequestError("request %s is %s; nothing to cancel" % (rid, e["state"]))
    why = (reason or "").strip() or "no reason given"
    if not _record_locked(pkt, {"type": "request", "t": _ts(), "op": "cancelled", "id": rid,
                                "by": by, "reason": why}):
        raise RequestError("a step of %s is running; cancel when it ends" % pkt.wpid[:8])
    e.update(state="cancelled", cancelled=_ts(), reason=why)
    _save(e, h)
    t = e["to"]
    if "path" not in t:
        return e, "no delegate packet"
    dpkt = Packet(t["path"])
    try:
        dm, dbody = dpkt.load_status()
    except (OSError, frontmatter.FrontMatterError) as ex:
        return e, "delegate unreadable: %s" % ex
    if t.get("batch", 1) != executor.batch_of(journal.read(dpkt.journal_path).records):
        return e, "delegate has moved on to other work; left alone"
    _record_locked(dpkt, {"type": "request", "t": _ts(), "op": "cancelled", "id": rid,
                          "by": by, "reason": why,
                          "from": {"project": e["from"]["project"], "wpid": pkt.wpid}})
    if dm["step"] > 0 or dm["state"] not in ("RUNNABLE", "PAUSED"):
        return e, "delegate %s is %s at step %s; left alone (`wpk pause` stops it)" % (
            dpkt.wpid[:8], dm["state"], dm["step"])
    reason_text = "request %s cancelled by %s: %s" % (rid, by, why)
    if dm["state"] == "PAUSED":
        dm["reason"] = reason_text
        dpkt.save_status(dm, dbody)
    else:
        out = executor.admin(dpkt, "pause", by=by, reason=reason_text)
        if out.code != executor.OK:
            return e, "delegate not paused: %s" % out.msg
    return e, "delegate %s paused; it never ran" % dpkt.wpid[:8]


# --- what a step and a person see ---------------------------------------------------------

# Delegate states in which nobody works on the request until someone acts.
STALLED = ("PAUSED", "NEEDS_INPUT", "FAILED")


def delegate_state(e):
    """The delegate packet's live (state, step, reason), or None (external, unreadable)."""
    t = e["to"]
    if "path" not in t:
        return None
    try:
        st, _ = Packet(t["path"]).load_status()
    except (OSError, frontmatter.FrontMatterError):
        return None
    return st.get("state"), st.get("step"), st.get("reason")


def _live(e):
    """What the delegate is doing, for a request that is out (docs/waiting-v1.md §5.2)."""
    d = delegate_state(e) if e["state"] == "open" else None
    if d is None:
        return ""
    state, step, reason = d
    out = "; delegate %s at step %s" % (state, step)
    if state in STALLED:
        out += " (%s): nobody is working on it until the owner acts" % (reason or "no reason")
    return out


def describe(e):
    s = {"sending": "not sent yet (sending stopped part-way)", "open": "out",
         "delivering": "back; recording it", "delivered": "back",
         "queued": "approved in the plan; it goes out when that packet is free",
         "refused": "NOT sent: %s" % e.get("reason"),
         "cancelled": "cancelled by the owner (%s): do not wait for it" % e.get("reason"),
         }.get(e["state"], e["state"])
    return "`%s` (%s): %s, sent %s; %s%s" % (e["id"], e["title"], _where(e), e.get("sent"), s,
                                            _live(e))


def section(wpid, h=None):
    """The step prompt's "Requests", or ""."""
    es = [e for e in entries(h, wpid) if e["from"]["wpid"] == wpid]
    if not es:
        return ""
    out = ["## Requests", "",
           "Work this task handed to another agent (state/requests/). A result comes "
           "back under \"From other packets\".", ""]
    out += ["- " + describe(e) for e in es]
    from . import landing, upward
    me = Packet(es[0]["from"]["path"])
    todo, may = upward.to_close(me, h), landing.section(me)
    if todo:
        out += ["", "**Yours to close:** %s. Check the work, land it and accept it, or return it, "
                "with `review:` (\"Closing a request\" in the protocol). `resume: done` is refused "
                "until then." % ", ".join("`%s`" % n for n in todo)]
    if may:
        out += ["", may.rstrip()]
    return "\n".join(out) + "\n\n"
