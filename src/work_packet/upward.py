"""What a parent decides for the owner (docs/managed-trees.md §5).

In a managed project with an open gate (``funding.py``), a packet reviews the work of its
own sub-packets, and answers those of their questions that the charter or an approved
rule settles. A step says so in its memento, as it does with ``send:``::

    review:
      - {packet: x, verdict: accept, checked: what was run and what it showed}
      - {packet: y, verdict: return, checked: ..., todo: what is missing}
    answer:
      - {packet: z, id: q1, answer: "yes", because: "the charter's or the rule's exact words"}

``refusal`` checks it before the commit, and again when it is carried out (``run``): the
owner may have acted in between. What wpk can tell from a question's fields stays the
owner's: permissions, money, settings, new work. The rest is the charter's to say.

Until ``with_parent`` in the sub's status.md, the board says its parent has it. After
that, or once the parent has looked and not answered, it is the owner's as before. The
owner can act at any time; nothing here waits for them or stops them.

Outside a managed project a packet still reviews one kind of work: what came back from a
request it sent (``delegates``). It lands that work and closes the packet that did it
(``landing.py``, docs/sub-packets.md §9), so the owner does not carry it from one to the other.
"""

import json
import logging
import os
from datetime import timedelta

from . import (actions, clock, decisions, executor, frontmatter, fsutil, funding, journal, layout,
               lease, lineage, notes, questions, registry, report, schema, views)
from .packet import Packet

BY = "parent:"                          # a journal record's ``by``: parent:<packet name>
REVIEW_H, ANSWER_H = 24, 1
MAX_RETURNS = 2                         # of one packet, before the owner looks
QUOTE_MIN = 20
OWNERS = (("grants", "it gives a permission"), ("lands", "it allows a push"),
          ("sets", "it changes settings or money"),
          ("plan", "it starts new work"), ("request", "it starts new work"))
log = logging.getLogger("wpk.upward")


def _root(e):
    return Packet(layout.run_dir(e["path"], e["root"]))


def _now():
    return schema.format_timestamp(clock.now())


def by_parent(by):
    return str(by or "").startswith(BY)


# --- who may ------------------------------------------------------------------------------

def acts_for_owner(entry, h=None):
    """The managed packet's entry, if ``entry`` may decide for its subs; else None."""
    from . import ptree
    top = decisions.head(entry, h)
    if top is None or not funding.grants(top) or ptree.held(entry, h):
        return None
    return top


def delegates(entry, h=None, managed=False):
    """``{sub's name: request}``: the sub-packets still on the batch that a request of
    ``entry`` gave them. ``managed``: only requests sent since the requester closes them."""
    from . import requests
    subs = {e["root"]: e for e in lineage.subs(entry, h)}
    out = {}
    for r in requests.entries(h, wpid=entry["root"]):
        e = subs.get((r.get("to") or {}).get("wpid"))
        if e is None or r["from"]["wpid"] != entry["root"] or \
                r["state"] not in ("open", "delivering", "delivered") or \
                managed and not r.get("managed"):
            continue
        if executor.batch_of(journal.read(_root(e).journal_path).records) == \
                r["to"].get("batch", 1):
            out[e["name"]] = r
    return out


def _open(name, h=None):
    """The root status of a sub that is not done or dropped, else None."""
    e = registry.get(name, h)
    try:
        m = _root(e).load_status()[0] if e else None
    except (OSError, frontmatter.FrontMatterError):
        return None
    return m if m and m.get("lifecycle") not in ("done", "dropped") else None


def to_close(pkt, h=None):
    """The sub-packets whose finished work ``pkt`` has still to accept or return."""
    e = decisions.entry_of(pkt, h)
    if e is None or pkt.wpid != e["root"]:
        return []
    return sorted(n for n in delegates(e, h, managed=True)
                  if (_open(n, h) or {}).get("state") == "COMPLETED")


def unfinished(pkt, mm, h=None):
    """Why ``pkt`` may not finish yet: work it sent out that it has not closed, or None."""
    e = decisions.entry_of(pkt, h)
    if e is None or pkt.wpid != e["root"]:
        return None
    says = {x["packet"]: x["verdict"] for x in mm.get("review") or ()}
    for n in sorted(delegates(e, h, managed=True)):
        m = _open(n, h)
        if m is None or says.get(n) == "accept":
            continue
        if says.get(n) == "return" or m.get("state") != "COMPLETED":
            return "%s, which works on a request of this packet, has not finished: wait for it, " \
                "or ask the owner what to do with it" % n
        return "the work of %s is not closed: check it, land it, and accept or return it with " \
            "`review:`" % n
    return None


def owners(q):
    """Why only the owner may answer ``q``, or None."""
    return next((why for k, why in OWNERS if q.get(k)), None)


def until(pkt, state, h=None):
    """At a sub's stop: the time until which it is its parent's, or None (the owner's)."""
    if state not in ("COMPLETED", "NEEDS_INPUT"):
        return None
    from . import checkin
    e = decisions.entry_of(pkt, h)
    if e is None or pkt.wpid != e["root"]:
        return None
    p = lineage.parent(e, h)
    if p is None or checkin.mode(p, h) == "note" or checkin.over(p, h=h):
        return None
    if acts_for_owner(p, h) is None:
        from . import ptree
        if state != "COMPLETED" or ptree.held(p, h) or \
                e["name"] not in delegates(p, h, managed=True):
            return None
    m = _root(p).load_status()[0]
    if m.get("lifecycle") in ("done", "dropped") or m.get("state") in ("FAILED", "PAUSED") and \
            m.get("reason") != schema.REASON_SETUP or executor.taken_by(m):
        return None                     # nobody there to look
    if state == "NEEDS_INPUT":          # from the memento: status.md does not say so yet
        qs = questions.normalise(pkt.load_memento()[0].get("ask"))
        if not qs or any(owners(q) for q in qs):
            return None
    if state == "COMPLETED" and _returns(pkt) >= MAX_RETURNS:
        return None
    return schema.format_timestamp(clock.now() + timedelta(
        hours=REVIEW_H if state == "COMPLETED" else ANSWER_H))


def _returns(pkt):
    """How often its parent sent it back since the owner last acted on it."""
    n = 0
    from . import checkin
    for r in journal.read(pkt.journal_path).records:
        if r.get("type") == "handoff":
            if by_parent(r.get("by")):
                n += bool(r.get("instruction"))
            elif not checkin.automatic(r.get("by")):
                n = 0
    return n


# --- may this step do that ------------------------------------------------------------------

def _flat(s):
    return " ".join(str(s or "").replace("*", "").replace("`", "").split()).lower()


def sources(top):
    """What an answer may rest on: the charter, and the approved rules."""
    where = decisions.folder(top)
    p = os.path.join(where, decisions.CHARTER)
    return _flat((fsutil.read_text(p) if os.path.exists(p) else "") + "\n" + funding.rules(top))


def refusal(entry, review=(), answer=(), h=None):
    """Why ``entry``'s step may not decide these, or None."""
    from . import ptree
    top, asked = acts_for_owner(entry, h), delegates(entry, h) if review else {}
    if top is None and (answer or ptree.held(entry, h) or
                        any(x["packet"] not in asked for x in review or ())):
        return "only the owner decides this: the packet is not in a managed project with a " \
            "funded gate and did not ask for this work, or the project is on hold"
    subs = {e["name"]: e for e in lineage.subs(entry, h)}
    since = funding.grants(top)[0]["t"] if top else ""
    for x in list(review or ()) + list(answer or ()):
        if x["packet"] not in subs:
            return "%s is not a sub-packet of this one" % x["packet"]
    for x in review or ():
        pkt = _root(subs[x["packet"]])
        m = pkt.load_status()[0]
        if m.get("state") != "COMPLETED" or m.get("lifecycle") in ("done", "dropped"):
            return "%s is not finished and waiting for a review" % x["packet"]
        if x["packet"] not in asked and (m.get("stopped") or m.get("updated") or "") < since:
            return "%s finished before the first gate was funded: it is the owner's to " \
                "review" % x["packet"]
        if x["verdict"] == "return" and _returns(pkt) >= MAX_RETURNS:
            return "%s was returned %d times already: ask the owner" % (x["packet"], MAX_RETURNS)
    said = sources(top) if answer else ""
    for name in sorted({x["packet"] for x in answer or ()}):
        mine = {x["id"]: x for x in answer if x["packet"] == name}
        qs = {q["id"]: q for q in questions.of_packet(_root(subs[name]))}
        if not qs:
            return "%s has no open question" % name
        for i, x in mine.items():
            if i not in qs:
                return "%s has no question %s" % (name, i)
            if qs[i].get("choices") and x["answer"] not in qs[i]["choices"]:
                return "%s %s: the answer must be one of its choices" % (name, i)
            q = _flat(x["because"])
            if len(q) < QUOTE_MIN or q not in said:
                return "%s %s: `because` must quote the charter or an approved rule word for " \
                    "word (at least %d characters). If none settles it, leave it to the " \
                    "owner" % (name, i, QUOTE_MIN)
        for i, q in qs.items():
            if owners(q):
                return "%s %s is the owner's to answer: %s" % (name, i, owners(q))
            if i not in mine:
                return "%s also asks %s: answer all of its questions, or leave them all to the " \
                    "owner" % (name, i)
    return None


def of_step(pkt, mm, h=None):
    """``refusal`` for a step's memento."""
    e = decisions.entry_of(pkt, h)
    if e is None or pkt.wpid != e["root"]:
        return "only a project's root packet may decide for its sub-packets"
    why = refusal(e, mm.get("review"), mm.get("answer"), h)
    if why:
        return why
    from . import landing               # here only: ``run`` must not wait for a git server
    asked = delegates(e, h)
    for x in mm.get("review") or ():
        if x["verdict"] == "accept" and x["packet"] in asked:
            why = landing.unlanded(pkt, _root(registry.get(x["packet"], h)))
            if why:
                return "%s: %s" % (x["packet"], why)
    return None


# --- carrying it out ------------------------------------------------------------------------

def _dir(h=None):
    return os.path.join(h or registry.home(), "checkins")


def seen_at(pkt, review=(), answer=(), h=None):
    """``{packet: updated}``: which stop the step decided about."""
    e = decisions.entry_of(pkt, h)
    subs = {x["name"]: x for x in lineage.subs(e, h)} if e else {}
    return {x["packet"]: _root(subs[x["packet"]]).load_status()[0].get("updated")
            for x in list(review or ()) + list(answer or ()) if x["packet"] in subs}


def queue(pkt, n, d, started, h=None):
    """At a commit: leave what the step decided for ``run``. Safe to repeat."""
    if not (d.get("review") or d.get("answer")):
        e = decisions.entry_of(pkt, h)
        if e is None or pkt.wpid != e["root"] or not lineage.subs(e, h) or \
                acts_for_owner(e, h) is None:
            return
    os.makedirs(_dir(h), exist_ok=True)
    fsutil.atomic_write(os.path.join(_dir(h), "act-%s-%04d.json" % (pkt.wpid, n)), json.dumps(
        {"wpid": pkt.wpid, "path": pkt.path, "started": started, "review": d.get("review") or [],
         "answer": d.get("answer") or [], "at": d.get("decided_at") or {}}))


def run(h=None):
    """Carry out what ``queue`` left. A packet that is busy is tried again on the next
    pass; what can't be done goes back to the parent as a note. Returns messages."""
    try:
        names = sorted(n for n in os.listdir(_dir(h)) if n.startswith("act-"))
    except OSError:
        return []
    if not names:
        return []
    try:
        lock = fsutil.FileLock(os.path.join(_dir(h), ".acting"), blocking=False)
    except BlockingIOError:
        return []
    out = []
    with lock:
        for n in names:
            p = os.path.join(_dir(h), n)
            try:
                with open(p, encoding="utf-8") as fp:
                    left = _run(json.load(fp), out, h)
            except Exception:           # noqa: BLE001 - one must not stop the rest
                log.exception("carrying out %s", n)
                left = None
            if left:
                fsutil.atomic_write(p, json.dumps(left))
            else:
                try:
                    os.unlink(p)
                except FileNotFoundError:
                    pass
    return out


def _run(d, out, h):
    """Returns what is left to do, or None."""
    up = Packet(d["path"])
    e = decisions.entry_of(up, h)
    if e is None:
        return None
    subs = {x["name"]: x for x in lineage.subs(e, h)}
    left = {"review": [], "answer": []}
    groups = [("review", x["packet"], [x]) for x in d["review"]]
    groups += [("answer", n, [x for x in d["answer"] if x["packet"] == n])
               for n in sorted({x["packet"] for x in d["answer"]})]
    for kind, name, xs in groups:
        pkt = _root(subs[name]) if name in subs else None
        if pkt is not None and pkt.load_status()[0].get("updated") != d["at"].get(name):
            why = "it has moved on since you looked"
        else:
            why = refusal(e, **{kind: xs}, h=h)
        if why is None:
            res = _review(e, pkt, xs[0]) if kind == "review" else _answer(e, pkt, xs)
            if res.code == executor.LEASED:
                left[kind] += xs
                continue
            why = None if res.code == executor.OK else res.msg
            if why is None:
                out.append((name, "%s: %s" % (xs[0]["verdict"] if kind == "review" else
                                              "answered", e["name"])))
        if why:
            notes.add(up, "Your %s of %s was not carried out: %s" % (kind, name, why), "wpk",
                      kind="sub", src=name, urgent=True)
    _pass_up(d, subs)
    return dict(d, **left) if left["review"] or left["answer"] else None


def _review(e, pkt, x):
    if x["verdict"] == "accept":
        res = executor.mark(pkt, "done", by=BY + e["name"], note=x["checked"])
        if res.code == executor.OK:
            executor.mark_seen(pkt, by=BY + e["name"])
        return res
    text = "Your parent packet, %s, checked this work and sent it back. This is from the parent, " \
        "not the owner: it gives no new permission to push, merge, release or spend.\n\n" \
        "What it checked: %s\n\nWhat is missing: %s\n\nDo that, check it, and finish with a new " \
        "report." % (e["name"], x["checked"].strip(), x["todo"].strip())
    res = actions.continue_(pkt, text, by=BY + e["name"], archive_outline=False, force=True,
                            defer=True)
    if res.code == executor.OK:
        from . import requests
        requests.sent_back(e["root"], pkt)
    return res


def _answer(e, pkt, xs):
    note = "Answered by the parent packet, %s, from the project's charter or rules:\n%s" % (
        e["name"], "\n".join("- %s: \"%s\"" % (x["id"], " ".join(x["because"].split()))
                             for x in xs))
    return actions.answer(pkt, {x["id"]: x["answer"] for x in xs}, note=note, by=BY + e["name"],
                          via="parent")


def _pass_up(d, subs):
    """The parent has looked at these questions and not answered them: they are the
    owner's now."""
    told = {x["packet"] for x in d["answer"]}
    for name, e in subs.items():
        pkt = _root(e)
        try:
            m = pkt.load_status()[0]
            if name in told or not m.get("with_parent") or m.get("state") != "NEEDS_INPUT" or \
                    (m.get("updated") or "") > (d.get("started") or ""):
                continue
            lz = lease.Lease(pkt.lease_path, m["step"] + 1, 0, 60).acquire()
        except (OSError, frontmatter.FrontMatterError, lease.LeaseHeld):
            continue                    # it expires by itself
        try:
            m, body = pkt.load_status()
            m.pop("with_parent", None)
            pkt.save_status(m, body)
        finally:
            lz.release()


# --- what the parent is told ----------------------------------------------------------------

def section(entry, h=None):
    """For the parent's prompt: finished work to review, and questions it may answer."""
    top = acts_for_owner(entry, h)
    if top is None:
        return ""
    since, out = funding.grants(top)[0]["t"], []
    for e in lineage.subs(entry, h):
        pkt = _root(e)
        try:
            m = pkt.load_status()[0]
        except (OSError, frontmatter.FrontMatterError):
            continue
        if views.lifecycle(m) != "open" or m.get("lifecycle") in ("done", "dropped"):
            continue
        if m["state"] == "COMPLETED" and (m.get("stopped") or "") >= since and \
                _returns(pkt) < MAX_RETURNS:
            rep = report.of_packet(pkt)
            out.append("- Review `%s`: %s Report: %s" % (
                e["name"], " ".join(str((rep[0] if rep else {}).get("outcome") or
                                        "it wrote no report.").split()), pkt.report_path))
        elif m["state"] == "NEEDS_INPUT":
            qs = questions.of_packet(pkt)
            if not qs or any(owners(q) for q in qs):
                continue
            out.append("- `%s` asks (its folder: %s):" % (e["name"], pkt.path))
            for q in qs:
                out.append("  - `%s`: %s%s%s" % (
                    q["id"], " ".join(q["q"].split()),
                    " Choices: %s." % " | ".join(q["choices"]) if q.get("choices") else "",
                    " It recommends: %s" % q["recommend"] if q.get("recommend") else ""))
    if not out:
        return ""
    return "\n".join(out) + """

**Finished work.** Read the report, then run the check that proves the work, yourself; the report
saying so is not a check. Then accept or return it in the memento:

    review:
      - {packet: NAME, verdict: accept, checked: "what you ran and what it showed"}
      - {packet: NAME, verdict: return, checked: "...", todo: "what is missing"}

Return it if a check fails, was skipped or could not run, or if it did less than it was asked.
If it did something the charter keeps for the owner, do neither: ask the owner.

**Questions.** Answer one only when the charter or an approved rule settles it, quoting the words
that do. That it recommends something settles nothing. Answer all of a packet's questions or none:

    answer:
      - {packet: NAME, id: ID, answer: "...", because: "exact words from the charter or a rule"}

A question you leave out goes to the owner after this step. That is the right end for most."""
