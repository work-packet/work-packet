"""A project's packets as one tree: what they are, and holding or freezing them all.

``packets.toml`` in a managed project's ``docs/dev`` has a row for each packet that was
ever in the tree (docs/project-learning.md §6): its parent, the plan item it was made
for, the decisions that started it, and how it ended. ``decisions.sync`` keeps it, so it
is current when a packet stops or is closed, and the row stays when the packet is gone.

``tree`` in the top packet's registry entry (docs/managed-trees.md §7):

- ``hold``: nothing in the tree starts. Running steps finish, and nothing else changes.
- ``frozen``: and its packets are off the boards (``frozen`` in each one's entry), with
  ``frozen.md`` saying where it stood. No files are removed.
- ``thaw``: only the top packet runs, to find out what has changed since. The rest wait
  until the owner funds a gate, or releases it.
"""

import os

from . import (actions, clock, decisions, executor, frontmatter, fsutil, journal, layout, lineage,
               notes, questions, registry, report, rules, schema, trail, views)
from .packet import Packet
from .tomlio import load_toml, save_toml

FILE, FROZEN = "packets.toml", "frozen.md"
KEEP = ("tree", "tree_by", "tree_at", "tree_reason")
THAW = """This project was set aside on %(at)s, and has just been taken up again. Nothing else in it
runs until the owner says so. Do not carry on where it left off. Things outside it have moved.

1. Read `%(file)s`: where it stood, what was open, and the versions it last worked with.
2. Bring each workspace it names back to where it can be used, without discarding anything.
3. Run the checks listed there again. Say plainly which pass, fail, or cannot run.
4. List what has changed since: dependencies, tools, upstream fixes that matter here.
5. Go through the open questions. Drop those that no longer matter, and say why.
6. Ask the owner one question: what the next gate should be, what it will cost, and whether the
   project is still worth going on with. Use `plan:` and `sets: {fund_usd: N}`; a yes sets the
   rest of the project going again.

Change no product code in this step.
"""


def _root(e):
    return Packet(layout.run_dir(e["path"], e["root"]))


def _status(e):
    try:
        return _root(e).load_status()
    except (OSError, frontmatter.FrontMatterError):
        return {}, ""


# --- the record -----------------------------------------------------------------------------

def rows(where):
    p = os.path.join(where, FILE)
    if not os.path.exists(p):
        return []
    return [r for r in load_toml(p).get("packet") or [] if r.get("wpid") and r.get("name")]


def _outcome(e, m):
    """(state, outcome): ``working``, ``waiting``, ``failed``, ``finished``, ``accepted``
    (by its parent), ``done`` or ``dropped``."""
    rep = report.of_packet(_root(e))
    text = " ".join(str((rep[0] if rep else {}).get("outcome") or "").split())
    if m.get("lifecycle") in ("done", "dropped"):
        st = m["lifecycle"]
    else:
        st = {"COMPLETED": "finished", "FAILED": "failed", "NEEDS_INPUT": "waiting",
              "PAUSED": "waiting"}.get(m.get("state"), "working")
    return st, text


def _judged(e):
    """The last time a parent or the owner closed it: ``{by, checked, at}``, or {}."""
    out = {}
    for r in journal.read(_root(e).journal_path).records:
        if r.get("type") == "admin" and r.get("op") == "done":
            out = {"by": trail.who(r.get("by")), "checked": r.get("note"), "at": r.get("t")}
        elif r.get("type") == "handoff" or r.get("op") == "reopen":
            out = {}
    return out


def _starts(fam, where, h):
    """``{packet name: {"item", "because"}}``: what each was made for, from the approved
    plans and the requests."""
    from . import requests
    ids = {d["key"]: d["id"] for d in decisions.load(where)}
    out = {}
    asked = {}
    for x in decisions.collect(fam):
        if not questions.is_yes(x["answer"]):
            continue
        for p in x["q"].get("plan") or ():
            r = out.setdefault(p["to"], {"item": str(p["item"]), "because": []})
            r["because"].append(ids.get(x["key"]))
        if x["q"].get("request"):
            asked[(x["key"].split(" ")[0], x["q"]["request"])] = ids.get(x["key"])
    for r in requests.entries(h):
        name = (r.get("to") or {}).get("project")
        d = asked.get(((r.get("from") or {}).get("wpid"), r.get("id")))
        if name and d:
            out.setdefault(name, {"item": r["id"], "because": []})["because"].append(d)
    return out


def sync(top, fam, where, h=None):
    """Bring ``packets.toml`` up to date; the caller holds the project's lock."""
    old = {r["wpid"]: r for r in rows(where)}
    live = {e["root"] for e in registry.entries(h)}
    mine = {e["root"] for e in fam}
    new = {w: r for w, r in old.items() if w in mine or w not in live}   # moved out: forget it
    why = _starts(fam, where, h)
    for e in fam:
        m, _ = _status(e)
        o = lineage.origin(e)
        st, outcome = _outcome(e, m)
        j = _judged(e)
        if st == "done" and j.get("by") == "packet":
            st = "accepted"
        s = why.get(e["name"]) or {}
        r = dict(old.get(e["root"]) or {}, name=e["name"], wpid=e["root"], state=st)
        r.setdefault("made", o.get("made_at") or e.get("created") or "")
        for k, v in (("parent", None if e["name"] == top["name"] else lineage.parent_wpid(o)),
                     ("item", s.get("item")),
                     ("because", sorted({d for d in s.get("because") or () if d})),
                     ("outcome", outcome), ("checked", j.get("checked")),
                     ("ended", j.get("at") or m.get("stopped"))):
            if v:
                r[k] = str(v) if not isinstance(v, list) else v
            elif k in ("checked", "ended"):
                r.pop(k, None)          # taken up again
        new[e["root"]] = {k: v for k, v in r.items() if v not in ("", None, [])}
    got = sorted(new.values(), key=lambda r: (str(r.get("made") or ""), r["name"]))
    if got != rows(where):
        save_toml(os.path.join(where, FILE), {"packet": got})
    return len(got)


def known(top):
    """The wpids of every packet that was ever in ``top``'s tree."""
    try:
        return {r["wpid"] for r in rows(decisions.folder(top))}
    except (OSError, ValueError):
        return set()


# --- showing it -----------------------------------------------------------------------------

def _word(e, m, h):
    if e is None:
        return "closed"
    if views.lifecycle(m) != "open":
        return "accepted by its parent" if _judged(e).get("by") == "packet" else \
            m.get("lifecycle") or "done"
    from . import schedules
    b = views.ball(m, views._live(_root(e), clock.now()), scheds=schedules.armed(e["path"], m))
    return {"question": "asks you", "failure": "failed", "review": "for you to review",
            "parent": "with its parent", "children": "waits on its sub-packets",
            "queued": "queued", "working": "running" if b["who"] == "agent" else "yours now",
            "scheduled": "asleep" if m.get("state") == "SLEEPING" else "scheduled", "external": "waits on a job"}.get(b["kind"], b["text"])


def view(entry, h=None):
    """The tree ``entry`` is in: ``{top, managed, tree, fund, rows, usd}``. A row: name,
    wpid, depth, live, state, usd (its own), total (with what is under it), item,
    because, outcome, checked."""
    from . import funding
    from .sched import budget
    top = decisions.head(entry, h) or ([entry] + lineage.ancestors(entry, h))[-1]
    man = decisions.managed(top)
    fam = decisions.family(top, h)
    kept, cost = {}, {}
    if man:
        where = decisions.folder(top)
        kept = {r["wpid"]: r for r in rows(where)}
        cost, _ = funding._costs(top, fam)
    else:
        for r in budget.ledger(fam):
            cost.setdefault(r.project, []).append(float(r.cost or 0))
    live = {e["root"]: e for e in fam}
    items = {w: dict(r) for w, r in kept.items()}
    for w, e in live.items():
        r = items.setdefault(w, {"name": e["name"], "wpid": w})
        if w != top["root"]:
            r["parent"] = lineage.parent_wpid(lineage.origin(e))
        m, _ = _status(e)
        r["outcome"] = _outcome(e, m)[1] or r.get("outcome")
        r["checked"] = _judged(e).get("checked")
        r["state"] = _word(e, m, h)
    kids, out, done = {}, [], set()
    for w, r in items.items():
        if w not in live:
            was = r.get("state")
            r["state"] = "closed" + (", accepted by its parent" if was == "accepted" else
                                     ", dropped" if was == "dropped" else "")
        up = r.get("parent") if r.get("parent") in items else top["root"]
        if w != top["root"]:
            kids.setdefault(up, []).append(r)

    def walk(r, depth):
        if r["wpid"] in done:
            return 0.0
        done.add(r["wpid"])
        own = sum(cost.get(r["name"]) or ())
        row = {"name": r["name"], "wpid": r["wpid"], "depth": depth, "live": r["wpid"] in live,
               "state": r["state"], "usd": own, "item": r.get("item"),
               "because": r.get("because") or [], "outcome": r.get("outcome"),
               "checked": r.get("checked")}
        out.append(row)
        row["total"] = own + sum(walk(k, depth + 1) for k in sorted(
            kids.get(r["wpid"], ()), key=lambda k: (str(k.get("made") or ""), k["name"])))
        return row["total"]
    total = walk(items[top["root"]], 0)
    f = funding.state(top, fam, h) if man else None
    return {"top": top["name"], "managed": bool(man), "tree": top.get("tree"),
            "why": top.get("tree_reason"), "at": top.get("tree_at"),
            "fund": f.text() if f else None, "rows": out, "usd": total,
            "folder": decisions.folder(top) if man else None,
            "drafts": len(rules.pending(top)) if man else 0}


STATES = {"hold": "on hold", "frozen": "frozen", "thaw": "thawing: only %s runs"}


def text(v):
    head = "%s: %d packet%s, $%.2f" % (v["top"], len(v["rows"]),
                                       "" if len(v["rows"]) == 1 else "s", v["usd"])
    if v["tree"]:
        s = STATES[v["tree"]]
        head += "; " + (s % v["top"] if "%s" in s else s) + " since " + str(v["at"]) + (
            " (%s)" % v["why"] if v["why"] else "")
    out = [head] + ([v["fund"]] if v["fund"] else [])
    if v.get("drafts"):
        out.append("%d drafted rule%s for you: `wpk rules %s`" % (
            v["drafts"], "" if v["drafts"] == 1 else "s", v["top"]))
    out.append("")
    w = max(2 * r["depth"] + len(r["name"]) for r in v["rows"])
    s = max(len(r["state"]) for r in v["rows"])
    for r in v["rows"]:
        why = " ".join(x for x in (("item %s" % r["item"]) if r["item"] else "",
                                   ", ".join(r["because"])) if x)
        out.append(("%-*s  $%6.2f  %-*s  %s" % (
            w, "  " * r["depth"] + r["name"], r["usd"], s, r["state"],
            "%s%s" % ("[%s] " % why if why else "", r["outcome"] or ""))).rstrip())
    return "\n".join(out)


# --- hold and freeze ------------------------------------------------------------------------

def held(entry, h=None):
    """The entry whose hold covers ``entry``, or None."""
    for e in [entry] + lineage.ancestors(entry, h):
        t = e.get("tree")
        if t and not (t == "thaw" and e["name"] == entry["name"]):
            return e
    if lineage.parent_wpid(lineage.origin(entry)):     # its parent may be closed
        top = decisions.head(entry, h)
        if top is not None and top.get("tree") and top["name"] != entry["name"]:
            return top
    return None


def of_projects(projs, h=None):
    """``{project name: the entry whose hold covers it}``, for the scheduler."""
    if not any(p.entry.get("tree") or p.entry.get("frozen") for p in projs.values()):
        return {}
    out = {}
    for name, p in projs.items():
        e = held(p.entry, h) or (p.entry if p.entry.get("frozen") else None)
        if e is not None:
            out[name] = e
    return out


def _mark(top, tree, by, reason, h):
    def change(e):
        for k in KEEP:
            e.pop(k, None)
        if tree:
            e.update(tree=tree, tree_by=by, tree_at=schema.format_timestamp(clock.now()))
            if reason and reason.strip():
                e["tree_reason"] = reason.strip()
    registry.update(top["name"], change, h)
    from .sched import events
    events.append("tree", h=h, by=by, project=top["name"], tree=tree or "run",
                  reason=reason or None)


def _bad(msg):
    return executor.Outcome(executor.USAGE, msg)


def hold(top, by, reason=None, h=None):
    if top.get("tree"):
        return _bad("%s is %s already" % (top["name"], top["tree"]))
    up = held(top, h)
    if up is not None:
        return _bad("%s is held with %s" % (top["name"], up["name"]))
    _mark(top, "hold", by, reason, h)
    return executor.Outcome(executor.OK, "%s and its sub-packets are on hold: nothing new starts, "
                            "running steps finish" % top["name"])


def release(top, by, h=None):
    if top.get("tree") == "frozen":
        return _bad("%s is frozen: thaw it (`wpk tree %s --thaw`)" % (top["name"], top["name"]))
    if not top.get("tree"):
        return _bad("%s is not on hold" % top["name"])
    _mark(top, None, by, None, h)
    return executor.Outcome(executor.OK, "%s and its sub-packets go on" % top["name"])


def _unsaved(fam, h):
    from . import closeout
    return ["%s: %s" % (e["name"], f["msg"]) for e in fam for f in closeout.check(e, h)["findings"]
            if f["severity"] == closeout.UNSAVED]


def freeze(top, by, reason=None, force=False, h=None):
    """Put the whole tree away. Refuses while a step runs, and, unless ``force``, while
    anything in its folders is saved nowhere else. Removes nothing."""
    if top.get("tree") == "frozen":
        return _bad("%s is frozen already" % top["name"])
    up = held(top, h)
    if up is not None and up["name"] != top["name"]:
        return _bad("%s is held with %s" % (top["name"], up["name"]))
    fam = decisions.family(top, h)
    was = {k: top[k] for k in KEEP if k in top}
    _mark(top, "hold", by, reason, h)       # nothing starts while we look

    def back(msg):
        registry.update(top["name"], lambda e: ([e.pop(k, None) for k in KEEP], e.update(was)), h)
        return _bad(msg)
    try:
        busy = [e["name"] for e in fam if any(
            views._live(p, clock.now()) for _, p, _, _ in views.packets(e["path"], e["root"]))]
        if busy:
            return back("a step is running in %s: hold the tree, and freeze it when that ends"
                        % ", ".join(busy))
        lost = _unsaved(fam, h)
        if lost and not force:
            return back("not saved anywhere else:\n  %s\nCommit and push it, or --force to freeze "
                        "it as it is (freezing removes no files)" % "\n  ".join(lost))
        if decisions.managed(top):
            decisions.sync(top, h)
        p = _summary(top, fam, reason, lost, h)
    except Exception:
        back("")
        raise
    for e in fam:
        registry.update(e["name"], lambda x: x.update(frozen=top["name"]), h)
    _mark(top, "frozen", by, reason, h)
    return executor.Outcome(executor.OK, "%s is frozen: %d packets are off the boards. Where it "
                            "stood: %s" % (top["name"], len(fam), p))


def _summary(top, fam, reason, lost, h):
    from . import workspace
    v = view(top, h)
    now = schema.format_timestamp(clock.now())
    out = ["# %s, frozen %s" % (top["name"], now), ""]
    if reason:
        out += ["Why: " + reason.strip(), ""]
    out += ["## Where it stood", "", "```", text(dict(v, tree=None)), "```", "", "## What was next",
            ""]
    asks, checks, vers = [], [], []
    for e in fam:
        m, body = _status(e)
        pkt = _root(e)
        if views.lifecycle(m) == "open" and m.get("state") != "COMPLETED":
            line = next((ln for ln in (body or "").splitlines() if ln.strip()), "")
            out.append("- %s (%s): %s" % (e["name"], m.get("state"), line.strip() or "not started"))
        for q in questions.of_packet(pkt):
            asks.append("- %s `%s`: %s%s" % (e["name"], q["id"], " ".join(q["q"].split()),
                                             " (it recommends: %s)" % q["recommend"]
                                             if q.get("recommend") else ""))
        c = _judged(e).get("checked")
        if c:
            checks.append("- %s: %s" % (e["name"], " ".join(c.split())))
        for repo, head in sorted((workspace.heads(pkt) or {}).items()):
            vers.append("- %s, %s: `%s`" % (e["name"], repo, head))
    for title, xs in (("Open questions", asks), ("Checks that passed", checks),
                      ("Versions", vers), ("Not saved anywhere else", ["- " + x for x in lost]),
                      ("Folders", ["- %s: %s" % (e["name"], layout.packet_folder(e["path"]))
                                   for e in fam])):
        out += ["", "## " + title, ""] + (xs or ["None recorded."])
    p = os.path.join(decisions.folder(top), FROZEN)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fsutil.atomic_write(p, "\n".join(out) + "\n")
    return p


def thaw(top, by, h=None):
    """Back on the boards, with only the top packet running, on ``THAW``."""
    if top.get("tree") != "frozen":
        return _bad("%s is not frozen" % top["name"])
    at = top.get("tree_at")
    for e in registry.entries(h):
        if e.get("frozen") == top["name"]:
            registry.update(e["name"], lambda x: x.pop("frozen", None), h)
    _mark(top, "thaw", by, None, h)
    pkt = _root(top)
    m, _ = _status(top)
    what = THAW % {"at": at, "file": os.path.join(decisions.folder(top), FROZEN)}
    if m.get("state") in executor.CONTINUE_FROM:
        old = ""
        if m["state"] in ("NEEDS_INPUT", "PAUSED"):
            try:
                old = pkt.load_memento()[1].strip()
            except (OSError, frontmatter.FrontMatterError):
                pass
        res = actions.continue_(pkt, what + ("\n## What it was to do when it was frozen\n\n%s\n"
                                             % old if old else ""), by=by, archive_outline=False,
                                force=True)
    else:
        notes.add(pkt, what, by, urgent=True)
        res = executor.admin(pkt, "wake", by=by) if m.get("state") == "SLEEPING" else \
            executor.Outcome(executor.OK, "")
    if res.code != executor.OK:
        return executor.Outcome(res.code, "%s is back on the boards, with everything held, but it "
                                "could not start looking: %s" % (top["name"], res.msg))
    return executor.Outcome(executor.OK, "%s is back on the boards. It looks at what has changed "
                            "and then asks you; the rest waits until you fund a gate or `wpk tree "
                            "%s --release`" % (top["name"], top["name"]))


def funded(top, h=None):
    """The owner funded a gate: a thawed tree goes on."""
    e = registry.get(top["name"], h)
    if e and e.get("tree") == "thaw":
        _mark(e, None, "owner", None, h)
