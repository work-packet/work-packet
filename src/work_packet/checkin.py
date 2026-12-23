"""Check-ins: a packet hears when its sub-packets stop (docs/sub-packets.md §3).

When a sub-packet finishes, fails, asks something or is stopped by a limit, ``sync``
leaves a note of kind ``sub`` for its parent, once per stop. A result that a request
brings back (``requests.py``) is the note for that stop.

Then it decides whether the parent must run for its notes:

- a failure, a question or a limit counts at once; anything else once none of
  the parent's sub-packets is still going;
- a SLEEPING parent wakes. A stopped one (COMPLETED, or never handed to the runner)
  gets a check-in step: the next batch, with ``INSTRUCTION``. One you paused, claimed or took,
  or that waits for your answer, only keeps the note;
- while someone works in the parent, their session shows the note instead;
- after ``max_checkins`` check-ins or ``checkin_budget_usd`` spent by the family since
  you last acted on the parent, or with ``checkin = "note"``, it asks you first.

State: ``$WPK_HOME/checkins/<sub wpid>.json`` is the last stop reported; ``since`` is
when this began (older stops and notes start nothing); ``mailbox/.checkin`` in the
parent lists the notes already acted on.
"""

import json
import logging
import os

from . import (clock, executor, frontmatter, fsutil, journal, layout, lease, lineage, notes,
               presence, questions, registry, schema, views)
from .packet import Packet

log = logging.getLogger(__name__)

BY = "wpk check-in"
DIR = "checkins"
HANDLED = ".checkin"
GOING = ("RUNNABLE", "SLEEPING")
KINDS = ("sub", "result")
OPEN_ITEMS_MAX = 2000
BEFORE_MAX = 4000

INSTRUCTION = """This is a check-in. Packets this one handed work to have reported, or the owner \
has marked one done or dropped it: see "From \
other packets" in the prompt. Nobody is here to talk to.

1. Read state/outline.md and state/env.md if they exist, and any plan they or "Last step's \
summary" name.
2. For each report: read the whole report at its path, then run the check that proves the \
work, where there is one. Tick the outline item, or say what failed. One the owner marked done needs no check. Open items that belong \
in the plan go in the plan; others go in `follow_ups:`.
3. Then do what the plan calls for, as "Check-ins" in the protocol says: send the next \
requests the owner has approved, ask the owner, wait for what is still out, or finish. \
Something the approved plan does not name is a question for the owner, not yours to start.

Under "Waiting for your decision", if the prompt has it: accept or return that work, and \
answer those questions, as it says. Any other question of a sub-packet is for the owner, who sees \
it on the board. Don't answer it. If you know something that packet lacks, send it with `wpk note <packet> -m "..."`.

Do no other work in this step. First line of the summary: what came back, and what happens \
next.
"""


# --- state --------------------------------------------------------------------------------

def _dir(h=None):
    return os.path.join(h or registry.home(), DIR)


def _load(wpid, h=None):
    try:
        with open(os.path.join(_dir(h), wpid + ".json"), encoding="utf-8") as fp:
            d = json.load(fp)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _save(wpid, rec, h=None):
    os.makedirs(_dir(h), exist_ok=True)
    fsutil.atomic_write(os.path.join(_dir(h), wpid + ".json"), json.dumps(rec) + "\n")


def _since(h=None):
    try:
        return fsutil.read_text(os.path.join(_dir(h), "since")).strip() or None
    except OSError:
        return None


def _handled(pkt):
    try:
        return set(fsutil.read_text(os.path.join(notes.inbox(pkt), HANDLED)).split())
    except OSError:
        return set()


def _handle(pkt, ns):
    with open(os.path.join(notes.inbox(pkt), HANDLED), "a", encoding="utf-8") as fp:
        fp.write("".join(n["id"] + "\n" for n in ns))


# --- what a sub-packet's stop is ------------------------------------------------------------

def _stop(meta):
    """The state to report, or None while it is going or you stopped it."""
    st = meta.get("state")
    if meta.get("lifecycle") in ("done", "dropped"):
        return None
    if st in ("COMPLETED", "FAILED", "NEEDS_INPUT"):
        return st
    return "PAUSED" if st == "PAUSED" and executor.stopped(meta) else None


def _key(meta, records):
    """Names one stop: the same for as long as nobody sets the packet going again."""
    acts = sum(1 for r in records if r.get("type") == "handoff" or (
        r.get("type") == "admin" and r.get("op") in ("resume", "wake")))
    return "%s:%s:%d" % (meta.get("state"), meta.get("step"), acts)


def _section(body, title):
    """The text under ``## title``."""
    out, on = [], False
    for ln in (body or "").splitlines():
        if ln.startswith("## "):
            on = ln[3:].strip().lower() == title.lower()
        elif on:
            out.append(ln)
    return "\n".join(out).strip()


def _clip(s, n):
    return s if len(s) <= n else s[:n].rsplit("\n", 1)[0] + "\n(cut here)"


def text(entry, pkt, meta):
    """What the parent is told about a stop."""
    from . import report
    st, name = meta["state"], entry["name"]
    where = os.path.join(pkt.path, "report.md")
    if st == "NEEDS_INPUT":
        yours = views.with_parent(meta)
        out = ["Sub-packet %s has a question%s:" % (name, "" if yours else " for the owner")]
        for q in questions.of_packet(pkt):
            out.append("- %s" % q["q"])
            if q.get("recommend"):
                out.append("  It recommends: %s" % q["recommend"])
        if len(out) == 1:
            out.append("- %s" % (meta.get("reason") or "(not given)"))
        out.append("%s Its folder: %s" % (
            'Look at it first: see "Waiting for your decision".' if yours else
            "The owner answers it on the board.", pkt.path))
        return _clip("\n".join(out), notes.TEXT_MAX - 100)
    if st == "PAUSED":
        return "Sub-packet %s was stopped by a limit: %s. Its folder: %s" % (
            name, meta.get("reason") or "no reason given", pkt.path)
    out = ["Sub-packet %s %s." % (name, "finished" if st == "COMPLETED" else "failed: %s" % (
        meta.get("reason") or "no reason given"))]
    rep = report.of_packet(pkt)
    if rep is None:
        out.append("It wrote no report. Its folder: %s" % pkt.path)
        return "\n".join(out)
    rm, rbody = rep
    out.append("Outcome: %s" % " ".join(str(rm.get("outcome") or "").split()))
    ds = [d for d in rm.get("deliverables") or () if isinstance(d, dict)]
    if ds:
        out.append("Deliverables:")
        out += ["- %s: %s" % (os.path.join(pkt.path, d.get("path", "")), d.get("what", ""))
                for d in ds]
    left = _section(rbody, "Open items")
    if left and left.strip(" -*.").lower() != "none":
        out += ["Open items:", _clip(left, OPEN_ITEMS_MAX)]
    out.append("The whole report: %s" % where)
    return _clip("\n".join(out), notes.TEXT_MAX - 100)


# --- the family -----------------------------------------------------------------------------

class _Tree:
    """The registered projects with a parent, read once per pass."""

    def __init__(self, h=None):
        self.entries = registry.entries(h)
        self.by_name = {e["name"]: e for e in self.entries}
        roots = {e["root"]: e for e in self.entries}
        self.up, self.kids, self._status = {}, {}, {}
        self.lost = {}                  # a parent that is gone (its wpid): its sub-packets
        for e in self.entries:
            w = lineage.parent_wpid(fsutil.cached(
                os.path.join(e["path"], "project.toml"), lambda _p, e=e: lineage.origin(e),
                "origin") or {}) if os.path.isfile(os.path.join(e["path"], "project.toml")) else None
            if not w:
                continue
            p = roots.get(w) or next((x for x in self.entries if os.path.isdir(
                layout.run_dir(x["path"], w))), None)
            if p is not None and p["name"] != e["name"]:
                self.up[e["name"]] = p
                self.kids.setdefault(p["name"], []).append(e)
            elif p is None:
                self.lost.setdefault(w, []).append(e)

    def root(self, e):
        return Packet(layout.run_dir(e["path"], e["root"]))

    def status(self, e):
        if e["name"] not in self._status:
            try:
                self._status[e["name"]] = self.root(e).load_status()[0]
            except (OSError, frontmatter.FrontMatterError):
                self._status[e["name"]] = {}
        return self._status[e["name"]]

    def going(self, e):
        return [k["name"] for k in self.kids.get(e["name"], ())
                if self.status(k).get("state") in GOING]

    def family(self, e):
        out, todo, seen = [], [e], set()
        while todo:
            x = todo.pop()
            if x["name"] not in seen:
                seen.add(x["name"])
                out.append(x)
                todo += self.kids.get(x["name"], ())
        return out


# --- limits ---------------------------------------------------------------------------------

def automatic(by):
    """Whether a journal record's ``by`` is wpk's own, not a person's."""
    by = str(by or "")
    return by in (BY, "wpk") or by.startswith("child ")


def _owner_acts(records):
    """(when you last set the packet going or None, check-ins since)."""
    at, n = None, 0
    for r in records:
        if r.get("type") == "handoff" or (r.get("type") == "admin" and r.get("op") in (
                "resume", "wake", "reopen")):
            if str(r.get("by") or "").startswith("parent:"):
                continue                # its parent, not you (upward.py)
            if r.get("by") == BY:
                n += 1
            elif not automatic(r.get("by")):
                at, n = r.get("t"), 0
    return at, n


def over(entry, tree=None, h=None):
    """Why this packet may not go on without you, or None."""
    from .sched import budget
    lim = lineage.limits(h)
    tree = tree or _Tree(h)
    at, n = _owner_acts(journal.read(tree.root(entry).journal_path).records)
    if n >= lim["max_checkins"]:
        return "it has checked in %d times since you last acted on it ([dispatch] " \
            "max_checkins)" % n
    from . import decisions, funding
    top = decisions.head(entry, h)
    f = funding.state(top, h=h) if top else None
    if f is not None:                   # an envelope takes the place of checkin_budget_usd
        return f.refusal(f.top)
    cap = float(lim["checkin_budget_usd"])
    if cap > 0:
        spent = sum(r.cost or 0 for r in budget.ledger(tree.family(entry))
                    if at is None or (r.end or "") > at)
        if spent >= cap:
            return "it and its sub-packets have spent $%.2f since you last acted on it " \
                "([dispatch] checkin_budget_usd is %g)" % (spent, cap)
    return None


def mode(entry, h=None):
    """``step`` or ``note``: the project's ``checkin``, else ``[dispatch] checkin``."""
    from . import project
    try:
        m = project.load_project(entry["path"]).get("checkin")
    except project.ProjectError:
        return "note"
    return m or lineage.limits(h)["checkin"]


# --- a pass ---------------------------------------------------------------------------------

def baseline(entry, h=None):
    """Note a packet's stop as already known: it stopped before it had this parent."""
    pkt = Packet(layout.run_dir(entry["path"], entry["root"]))
    try:
        meta = pkt.load_status()[0]
    except (OSError, frontmatter.FrontMatterError):
        return
    if _stop(meta):
        _save(entry["root"], {"updated": meta.get("updated"), "requests": [], "key": _key(
            meta, journal.read(pkt.journal_path).records)}, h)


def sync(h=None):
    """Report stops, then wake or start parents. Returns [(packet name, message)]."""
    tree = _Tree(h)
    began = _since(h)
    if began is None:
        for name in tree.up:
            baseline(tree.by_name[name], h)
        os.makedirs(_dir(h), exist_ok=True)
        fsutil.atomic_write(os.path.join(_dir(h), "since"),
                            schema.format_timestamp(clock.now()) + "\n")
        return []
    out, stopped = [], []
    reqs = None
    for name, p in sorted(tree.up.items()):
        e = tree.by_name[name]
        try:
            meta = tree.status(e)
            if not _stop(meta):
                continue
            rec = _load(e["root"], h) or {}
            if rec.get("updated") == meta.get("updated") and not rec.get("writing"):
                continue
            stopped.append(e)
            if reqs is None:
                from . import requests
                reqs = requests.entries(h)
            if _report(tree, e, p, meta, rec, reqs, h):
                out.append((name, "reported to %s" % p["name"]))
        except Exception:               # noqa: BLE001 - one packet must not stop the rest
            log.exception("check-in: reporting %s", name)
    _keep(stopped, h)
    from . import ptree
    for e in tree.entries:
        try:
            if ptree.held(e, h):
                continue                # when it is released
            msg = _wake(tree, e, began, h)
        except Exception:               # noqa: BLE001
            log.exception("check-in: %s", e["name"])
            continue
        if msg:
            out.append((e["name"], msg))
    return out


def _keep(stopped, h):
    """Bring the records of the managed trees they are in up to date (``trail.py``)."""
    from . import decisions
    tops = {}
    for e in stopped:
        try:
            top = decisions.head(e, h)
            if top:
                tops[top["name"]] = top
        except Exception:               # noqa: BLE001
            log.exception("check-in: the managed tree of %s", e["name"])
    for name, top in tops.items():
        try:
            decisions.sync(top, h)
        except Exception:               # noqa: BLE001 - the next sync has it
            log.exception("check-in: keeping the records of %s", name)


def _report(tree, e, p, meta, rec, reqs, h):
    pkt = tree.root(e)
    records = journal.read(pkt.journal_path).records
    key, up = _key(meta, records), tree.root(p)
    used = list(rec.get("requests") or ())
    if rec.get("key") == key and not rec.get("writing"):
        _save(e["root"], dict(rec, updated=meta.get("updated")), h)
        return False
    if meta["state"] in ("COMPLETED", "FAILED"):
        batch = executor.batch_of(records)
        for r in reqs:                  # the request's own result is this stop's note
            rk = "%s--%s" % (r["from"]["wpid"], r["id"])
            if r.get("returned"):       # out again: this is a new result
                rk += "--%d" % r["to"].get("batch", 1)
            if r["to"].get("wpid") == e["root"] and r["to"].get("batch", 1) == batch and \
                    r["from"]["wpid"] == up.wpid and rk not in used and \
                    r["state"] in ("open", "delivering", "delivered"):
                _save(e["root"], {"updated": meta.get("updated"), "key": key,
                                  "requests": used + [rk]}, h)
                return False
    new = {"updated": meta.get("updated"), "key": key, "requests": used}
    if tree.status(p).get("lifecycle") in ("done", "dropped") or not tree.status(p):
        _save(e["root"], new, h)
        return False
    nid = rec.get("writing") if rec.get("key") == key else None
    nid = nid or "%s-sub-%s-%s" % (clock.now().strftime("%Y%m%dT%H%M%S"), e["root"][:8],
                                   key.rsplit(":", 1)[1])
    _save(e["root"], dict(new, writing=nid), h)     # a crash here writes the same note again
    notes.add(up, text(e, pkt, meta), BY, nid=nid, kind="sub", src=e["name"],
              urgent=meta["state"] != "COMPLETED")
    _save(e["root"], new, h)
    return True


def _wake(tree, e, began, h):
    pkt = tree.root(e)
    if not os.path.isdir(notes.inbox(pkt)):
        return None
    meta = tree.status(e)
    st = meta.get("state")
    parked = st == "COMPLETED" or (st == "PAUSED" and meta.get("reason") == schema.REASON_SETUP)
    if not (parked or st == "SLEEPING") or executor.taken_by(meta) or \
            meta.get("lifecycle") in ("done", "dropped"):
        return None
    done = _handled(pkt)
    ns = [n for n in notes.queued(pkt) if notes.kind_of(n) in KINDS and n["id"] not in done
          and (n.get("t") or "") >= began]
    if not ns:
        return None
    urgent = any(n.get("urgent") for n in ns)
    if not urgent and (tree.going(e) or (st == "SLEEPING" and meta.get("waiting_on"))):
        return None                     # one check-in for them all; a wait has its own wake
    held = lease.read(pkt.lease_path)
    if held is not None and not lease.is_stale(held, clock.now()):
        return None                     # a step is running: it, or the next pass, sees them
    if st == "SLEEPING":
        if executor.held_reason(meta) or over(e, tree, h):
            return None                 # it wakes by itself, and sees them then
        res = executor.admin(pkt, "wake", by=BY, defer=True)
        if res.code != executor.OK:
            return None
        _handle(pkt, ns)
        return "woken: %s" % _names(ns)
    if presence.attended(e["path"])[0]:
        return None                     # their session shows it at the next prompt
    shown = notes.shown_to_sessions(pkt)
    if all(n["id"] in shown for n in ns):
        _handle(pkt, ns)
        return None
    why = "checkin = \"note\" is set, so it does not run by itself" \
        if mode(e, h) == "note" else over(e, tree, h)
    if why:
        res = _ask(pkt, ns, why)
    else:
        res = executor.admin(pkt, "continue", instruction=_instruction(pkt), by=BY, defer=True,
                             archive_outline=False, force=True)
    if res.code != executor.OK:
        log.info("check-in of %s: %s", e["name"], res.msg)
        return None
    _handle(pkt, ns)
    return ("asks you first: %s" if why else "check-in step: %s") % _names(ns)


def _names(ns):
    return ", ".join(sorted({n.get("src") or "?" for n in ns}))


def _instruction(pkt):
    """``INSTRUCTION``, with what the packet was to do next, if it said."""
    try:
        before = pkt.load_memento()[1].strip()
    except (OSError, frontmatter.FrontMatterError):
        before = ""
    if not before:
        return INSTRUCTION
    return "%s\n## What this packet was to do before the check-in\n\n%s\n" % (
        INSTRUCTION, _clip(before, BEFORE_MAX))


def _ask(pkt, ns, why):
    """Make the check-in a question to the owner; their answer starts it."""
    try:
        meta, _ = pkt.load_status()
        lz = lease.Lease(pkt.lease_path, meta["step"] + 1, 0, 60).acquire()
    except lease.LeaseHeld as ex:
        return executor.Outcome(executor.LEASED, str(ex))
    try:
        meta, body = pkt.load_status()
        old = meta["state"]
        if old not in ("COMPLETED", "PAUSED"):
            return executor.Outcome(executor.NOT_RUNNABLE, "it is %s" % old)
        q = {"id": "checkin", "q": "%s reported back. Let this packet read the reports and go on "
             "with the plan?" % _names(ns),
             "context": "It did not start by itself: %s." % why, "recommend": "yes"}
        text_ = _instruction(pkt) + "\nThe owner was asked whether to do this. If the answer " \
            "is no, change nothing and finish.\n"
        if old == "COMPLETED":
            executor._archive_report(pkt, executor.batch_of(
                journal.read(pkt.journal_path).records))
        fsutil.atomic_write(pkt.memento_path, frontmatter.dump(
            {"resume": "now", "ask": [q]}, text_))
        now = schema.format_timestamp(clock.now())
        meta.update(state="NEEDS_INPUT", reason=q["q"], wake_at=None, updated=now,
                    lifecycle="open")
        meta.pop("stopped", None)
        pkt.save_status(meta, body)
        journal.append(pkt.journal_path, {"type": "admin", "t": now, "op": "checkin-ask",
                                          "by": BY, "from": old, "to": "NEEDS_INPUT",
                                          "reason": why})
        return executor.Outcome(executor.OK, "asked")
    finally:
        lz.release()
