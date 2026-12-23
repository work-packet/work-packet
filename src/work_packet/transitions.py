"""A parent hears when someone changes the state of its sub-packet (docs/sub-packets.md §3).

``checkin.py`` tells a parent when a sub's *step* ends. This is the other half: a person
marks the sub done, drops it, or opens it again, on the board, with ``wpk``, or by closing
it. The parent's plan may rest on that, so it looks at the plan again.

    done, dropped   the parent is woken, or gets a check-in step
    open again      the parent is told, and sees it in its next step

What the parent does to its own sub (``upward.py``) is not news to it. Pausing and handing
off are left out: opening a packet in an editor does both, many times a day.

``record`` runs in the change itself, since a packet that is closed is no longer registered
a moment later. ``sync`` tells the parents once nothing has changed for ``SETTLE_S``: doing
eight at once is one check-in, and a change taken back is none. If the parent had asked the
sub for the work (a request), this is the request's result, so a ``wait`` on it ends.
"""

import json
import logging
import os

from . import (checkin, clock, decisions, executor, frontmatter, fsutil, lineage, notes, questions,
               registry, report, schema, trail)
from .packet import Packet

SETTLE_S = 60
WAKES = ("done", "dropped")
DONE = """The owner has accepted it: do not review it again. Look at the plan again in this light. Tick \
what it completes; with no report, look in its folder for what was done. Send what it unblocks, if \
that is approved. Take out what it makes unnecessary. Ask the owner about anything else."""
DROPPED = """It will not be finished. Do not start it again, or do its work here. Find what in the plan \
depended on it, and what else that changes, and ask the owner how to go on if the goal is affected."""
OPEN = "Do not count on it as finished, and do not start its work again elsewhere."
log = logging.getLogger("wpk.transitions")


def _dir(h=None):
    return os.path.join(h or registry.home(), "checkins")


def _path(wpid, h=None):
    return os.path.join(_dir(h), "moved-%s.json" % wpid)


def _lock(h=None):
    os.makedirs(_dir(h), exist_ok=True)
    return fsutil.FileLock(os.path.join(_dir(h), ".moving"))


def _load(p):
    try:
        with open(p, encoding="utf-8") as fp:
            return json.load(fp)
    except (OSError, ValueError):
        return None


def _before(pkt, meta):
    """Where it stood, in words."""
    st, why = meta.get("state"), meta.get("reason")
    if st == "NEEDS_INPUT":
        return "it was asking: %s" % "; ".join(" ".join(q["q"].split()) for q in
                                               questions.of_packet(pkt)) or why
    if st == "PAUSED" and why == schema.REASON_SETUP:
        return "the runner had not started on it"
    return {"COMPLETED": "its work was finished", "FAILED": "it had failed: %s" % why,
            "PAUSED": "it was paused: %s" % why, "RUNNABLE": "it was under way",
            "SLEEPING": "it was under way, asleep"}.get(st, "it was %s" % st)


def _facts(pkt, meta, body):
    out = []
    rep = report.of_packet(pkt)
    if rep and meta.get("state") in ("COMPLETED", "FAILED"):
        out += ["Outcome: %s" % " ".join(str(rep[0].get("outcome") or "").split()),
                "The whole report: %s" % pkt.report_path]
    else:
        line = next((ln.strip() for ln in (body or "").splitlines() if ln.strip()), "")
        out.append("It has no report of its last work.%s" % (
            " Its last summary: %s" % line if line else ""))
    return out + ["Its folder: %s" % pkt.path]


def record(pkt, was, now, by, note=None, before=None, h=None):
    """``pkt`` went from ``was`` to ``now`` (open, done, dropped). ``before``: its status.md
    until then. Never raises: the change itself stands."""
    try:
        e = decisions.entry_of(pkt, h)
        p = lineage.parent(e, h) if e and pkt.wpid == e["root"] else None
        if p is None or was == now or by == "parent:" + p["name"]:
            return
        meta, body = pkt.load_status()
        meta = before or meta
        with _lock(h):
            old = _load(_path(pkt.wpid, h)) or {}
            was = old.get("was", was)
            if was == now:              # taken back before anyone was told
                os.unlink(_path(pkt.wpid, h))
                return
            fsutil.atomic_write(_path(pkt.wpid, h), json.dumps({
                "name": e["name"], "wpid": pkt.wpid, "parent": p["root"], "was": was, "now": now,
                "by": trail.who(by), "note": (note or "").strip(),
                "before": old.get("before") or _before(pkt, meta),
                "facts": _facts(pkt, meta, body),
                "t": schema.format_timestamp(clock.now())}))
    except Exception:                   # noqa: BLE001
        log.exception("recording that %s is %s", pkt.wpid[:8], now)


def _text(d):
    who = {"owner": "The owner", "packet": "Another packet"}.get(d["by"], "wpk")
    what = {"done": "marked sub-packet %s done", "dropped": "dropped sub-packet %s",
            "open": "opened sub-packet %s again, which was " + d["was"]}[d["now"]] % d["name"]
    out = ["%s %s. Before that, %s." % (who, what, d["before"].rstrip("."))]
    if d["note"]:
        out.append("They said: %s" % d["note"])
    return "\n".join(out + d["facts"] + [
        {"done": DONE, "dropped": DROPPED, "open": OPEN}[d["now"]]])[:notes.TEXT_MAX - 100]


def sync(h=None):
    """Tell the parents. Returns ``[(packet name, message)]``. ``checkin.sync``, next in the
    same pass, wakes them."""
    try:
        names = [n for n in os.listdir(_dir(h)) if n.startswith("moved-")]
    except OSError:
        return []
    if not names:
        return []
    out, tops, now = [], [], clock.now()
    with _lock(h):
        groups = {}
        for n in sorted(names):
            p = os.path.join(_dir(h), n)
            d = _load(p)
            if d is None:
                os.unlink(p)
            else:
                groups.setdefault(d["parent"], []).append((p, d))
        for root, xs in groups.items():
            last = max(schema.parse_timestamp(d["t"]) for _, d in xs)
            if 0 <= (now - last).total_seconds() < SETTLE_S:
                continue                # more may be coming
            up = next((e for e in registry.entries(h) if e["root"] == root), None)
            for p, d in xs:
                try:
                    if up is not None and _tell(up, d, h):
                        out.append((d["name"], "%s: told %s" % (d["now"], up["name"])))
                except Exception:       # noqa: BLE001 - tried again on the next pass
                    log.exception("telling the parent of %s", d["name"])
                    continue
                os.unlink(p)
            if up is not None:
                tops.append(up)
    checkin._keep(tops, h)
    return out


def _tell(up, d, h):
    from . import layout, requests
    pkt = Packet(layout.run_dir(up["path"], up["root"]))
    try:
        if pkt.load_status()[0].get("lifecycle") in ("done", "dropped"):
            return False
    except (OSError, frontmatter.FrontMatterError):
        return False
    text, told = _text(d), False
    if d["now"] in WAKES:
        for e in requests.entries(h, wpid=pkt.wpid):
            if (e.get("to") or {}).get("wpid") == d["wpid"] and e["state"] == "open":
                requests.deliver(e, text, d["now"], checkin.BY, h)
                told = True
    if not told:
        # A fixed id: a crash before the record goes writes the same note again.
        nid = "%s-moved-%s" % (schema.parse_timestamp(d["t"]).strftime("%Y%m%dT%H%M%S"),
                               d["wpid"][:8])
        n = notes.add(pkt, text, checkin.BY, nid=nid, kind="sub", src=d["name"],
                      urgent=d["now"] in WAKES)
        if d["now"] not in WAKES:
            checkin._handle(pkt, [n])   # for its next step, whenever that is
    return True
