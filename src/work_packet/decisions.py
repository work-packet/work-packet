"""What the owner decided, kept with the project (docs/project-learning.md §3).

A packet with ``managed = true`` in its ``project.toml`` heads a managed tree: itself
and its sub-packets. Each answer the owner gives in the tree becomes an entry in
``docs/dev/decisions.md`` in that packet's folder, or in the folder ``managed`` names
(for a packet whose own folder is a checkout of a public repo). How the tree ran is kept
beside it (``trail.py``).

The packets' journals hold every answer already, so there is one operation, ``sync``:
append the answers the file does not have. It runs after each answer, and run on an old
tree it fills in the past. Entries are only ever appended; no model is involved.

``predict`` asks a model what the owner would say, showing it only the question and the
decisions made before it. That is as blind after the answer as before it, so it never
delays or sways one. Results go in ``predictions.jsonl`` beside the file.
"""

import json
import os
import re

from . import clock, fsutil, journal, layout, lineage, questions, registry, schema

DIR = os.path.join("docs", "dev")
FILE, PREDICTIONS, CHARTER = "decisions.md", "predictions.jsonl", "charter.md"
UNSORTED = "unsorted"
PARENT = "parent"                       # answered by the packet's parent (upward.py)
HEAD = """# Decisions

What was decided, oldest first: by the owner, or by a parent packet citing the charter or a rule. wpk appends to this file; to change a decision, make a new
one. (docs/project-learning.md)
"""
_ENTRY = re.compile(r"^### (D-(\d+)) · (\S+) · (\S+)$", re.M)
_FIELD = re.compile(r"^- (Choices|Recommended|Because|Answered|Applies to|By|Overturns|Note|Source): (.*)$", re.M)
SAME, DIFFERS, BULK, NONE = ("same as the recommendation", "differs from the recommendation",
                             "took the recommendations in one go", "nothing was recommended")


# --- the tree -------------------------------------------------------------------------------

def managed(entry):
    """``True``, the folder its files go in, or ``False``."""
    from . import project
    try:
        return project.load_project(entry["path"]).get("managed") or False
    except project.ProjectError:
        return False


def head(entry, h=None):
    """The entry of the managed packet ``entry`` belongs to (the nearest), or None."""
    line = [entry] + lineage.ancestors(entry, h)
    top = next((e for e in line if managed(e)), None)
    w = lineage.parent_wpid(lineage.origin(line[-1])) if top is None else None
    if w and lineage.parent(line[-1], h) is None:       # its parent was closed (ptree.py)
        from . import ptree
        return next((e for e in registry.entries(h) if managed(e) and w in ptree.known(e)), None)
    return top


def family(entry, h=None):
    """``entry`` and every sub-packet below it; of a managed packet, those under packets
    since closed too."""
    out, todo = [], [entry]
    if managed(entry):
        from . import ptree
        was = ptree.known(entry)
        todo += [e for e in registry.entries(h) if was and e["root"] != entry["root"]
                 and lineage.parent_wpid(lineage.origin(e)) in was and lineage.parent(e, h) is None]
    while todo:
        e = todo.pop(0)
        if e["name"] not in {x["name"] for x in out}:
            out.append(e)
            todo += lineage.subs(e, h)
    return out


def folder(entry):
    m = managed(entry)
    return os.path.join(m if isinstance(m, str) else layout.packet_folder(entry["path"]), DIR)


# --- answers, from the journals ------------------------------------------------------------

def _line(s):
    return " ".join(str(s or "").split())


def same(answer, recommend):
    """Whether an answer is the recommendation, give or take what was added to it."""
    a, r = _line(answer).lower().rstrip(".!"), _line(recommend).lower().rstrip(".!")
    if not a or not r:
        return False
    if questions.is_yes(r):
        return questions.is_yes(a) or re.match(r"yes\b", a) is not None
    return a == r or re.match(re.escape(r) + r"(?!\w)", a) is not None


def answered(q, answer, taken=()):
    if q["id"] in taken:
        return BULK
    if not q.get("recommend"):
        return NONE
    return SAME if same(answer, q["recommend"]) else DIFFERS


def collect(entries):
    """Every answer in the packets' journals, oldest first."""
    from . import checkin
    out = []
    for e in entries:
        runs = layout.runs_dir(e["path"])
        try:
            wpids = [w for w in os.listdir(runs) if schema.is_wpid(w)]
        except OSError:
            continue
        for w in wpids:
            path = os.path.join(runs, w, "journal.jsonl")
            for r in journal.read(path).records if os.path.exists(path) else ():
                ans, qs = r.get("answers"), r.get("questions")
                if r.get("type") != "handoff" or not isinstance(ans, dict) or \
                        not isinstance(qs, list) or checkin.automatic(r.get("by")):
                    continue
                for q in qs:
                    if isinstance(q, dict) and q.get("rule"):
                        continue        # rules.jsonl has it (rules.py)
                    a = ans.get(q.get("id")) if isinstance(q, dict) else None
                    if isinstance(a, str) and a.strip():
                        out.append({"q": q, "answer": a, "note": r.get("note"), "t": r["t"],
                                    "name": e["name"], "by": PARENT if str(
                                        r.get("by")).startswith("parent:") else "owner",
                                    "general": q["id"] in (r.get("general") or ()),
                                    "how": answered(q, a, r.get("taken") or ()),
                                    "key": "%s %s %s" % (w, r["t"], q["id"])})
    return sorted(out, key=lambda x: (x["t"], x["name"]))


def _format(n, x):
    q = x["q"]
    out = ["### D-%03d · %s · %s" % (n, x["t"][:10], q.get("kind") or UNSORTED), "",
           "**Q:** " + _line(q["q"]), ""]
    if q.get("context"):
        out += ["> " + ln if ln.strip() else ">" for ln in q["context"].strip().splitlines()]
        out.append("")
    out += ["**A:** " + _line(x["answer"]), ""]
    for k, v in (("Choices", " | ".join(_line(c) for c in q.get("choices") or ())),
                 ("Recommended", q.get("recommend")), ("Because", q.get("why")),
                 ("Answered", x["how"]),
                 ("Applies to", "the whole project" if x.get("general") else None), ("By", x.get("by") or "owner"), ("Overturns", x.get("overturns")), ("Note", x.get("note")),
                 ("Source", "%s %s" % (x["name"], x["key"]))):
        if v:
            out.append("- %s: %s" % (k, _line(v)))
    return "\n".join(out) + "\n"


def parse(text):
    """The entries of ``decisions.md``."""
    marks = list(_ENTRY.finditer(text))
    out = []
    for m, nxt in zip(marks, marks[1:] + [None]):
        body = text[m.end():nxt.start() if nxt else len(text)]
        d = {k.lower(): v for k, v in _FIELD.findall(body)}
        q = re.search(r"^\*\*Q:\*\* (.*)$", body, re.M)
        a = re.search(r"^\*\*A:\*\* (.*)$", body, re.M)
        out.append({"id": m.group(1), "n": int(m.group(2)), "date": m.group(3),
                    "kind": m.group(4), "q": q.group(1) if q else "",
                    "a": a.group(1) if a else "",
                    "context": "\n".join(ln[1:].strip() for ln in body.splitlines()
                                         if ln.startswith(">")),
                    "choices": [c for c in d.get("choices", "").split(" | ") if c],
                    "recommend": d.get("recommended"), "why": d.get("because"),
                    "by": d.get("by") or "owner", "overturns": d.get("overturns"),
                    "general": bool(d.get("applies to")),
                    "how": d.get("answered"), "note": d.get("note"),
                    "name": d.get("source", "").split(" ")[0],
                    "key": d.get("source", "").partition(" ")[2]})
    return out


def load(where):
    p = os.path.join(where, FILE)
    return parse(fsutil.read_text(p)) if os.path.exists(p) else []


def sync(entry, h=None, where=None):
    """Append the tree's answers that ``decisions.md`` lacks, and what ``trail`` keeps.
    Returns how many answers."""
    from . import ptree, trail
    fam = family(entry, h)
    where = where or folder(entry)
    os.makedirs(where, exist_ok=True)
    locks = os.path.join(h or registry.home(), "locks")
    os.makedirs(locks, exist_ok=True)
    with fsutil.FileLock(os.path.join(locks, "decisions-%s" % entry["root"])):
        new = collect(fam)
        p = os.path.join(where, FILE)
        text = fsutil.read_text(p) if os.path.exists(p) else HEAD
        have = parse(text)
        keys = {d["key"] for d in have}
        new = [x for x in new if x["key"] not in keys]
        if new:
            n = max([d["n"] for d in have] or [0])
            fsutil.atomic_write(p, text.rstrip("\n") + "\n\n" + "\n".join(
                _format(n + i, x) for i, x in enumerate(new, 1)))
        trail.sync(fam, where)
        ptree.sync(entry, fam, where, h)
    return len(new)


def keep(entry, h=None):
    """``sync`` the managed tree ``entry`` is in, if any."""
    top = head(entry, h)
    return sync(top, h) if top else 0


def entry_of(pkt, h=None):
    from .project import project_of
    proj = project_of(pkt.path)
    return next((x for x in registry.entries(h) if proj and os.path.realpath(x["path"])
                 == os.path.realpath(proj)), None)


def of_packet(pkt, h=None):
    """The entry heading the managed tree ``pkt`` is in, or None."""
    e = entry_of(pkt, h)
    return head(e, h) if e else None


def after_answer(pkt, h=None):
    """Record an answer just given in a managed tree. Never raises: the journal has it,
    and the next ``sync`` picks it up."""
    import logging
    try:
        e = entry_of(pkt, h)
        return keep(e, h) if e else 0
    except Exception:                   # noqa: BLE001
        logging.getLogger("wpk.decisions").exception("recording an answer of %s", pkt.wpid)
        return 0


def overturn(entry, did, answer, h=None):
    """The owner decides ``did`` differently: a new entry, and a note to the packet that
    asked, its parent and the top packet. Returns (the new entry's id, who was told)."""
    from . import notes
    from .packet import Packet
    where = folder(entry)
    sync(entry, h)
    with fsutil.FileLock(os.path.join(h or registry.home(), "locks",
                                      "decisions-%s" % entry["root"])):
        ds = load(where)
        d = next((x for x in ds if x["id"] == did), None)
        if d is None:
            raise ValueError("no decision %s" % did)
        if any(x["overturns"] == did for x in ds):
            raise ValueError("%s was overturned already" % did)
        n, t = max(x["n"] for x in ds) + 1, schema.format_timestamp(clock.now())
        p = os.path.join(where, FILE)
        fsutil.atomic_write(p, fsutil.read_text(p).rstrip("\n") + "\n\n" + _format(n, {
            "q": {"q": d["q"], "id": did, "context": d["context"], "choices": d["choices"],
                  "kind": d["kind"]}, "answer": answer, "how": "changed by the owner", "t": t,
            "overturns": did, "name": d["name"], "key": "overturn %s %s" % (t, did)}))
    new, told = "D-%03d" % n, []
    from . import rules
    off = rules.suspend(entry, did, (d["note"] or "") if d["by"] == PARENT else "", h)
    e = registry.get(d["name"], h)
    text = "The owner changed %s, now %s. The question was: %s\nIt was answered: %s\nThe answer " \
        "is now: %s\nFind what was done on the old answer, and put it right." % (
            did, new, d["q"], d["a"], _line(answer))
    if d["by"] == PARENT:
        text += "\nIt had been settled from this: %s\nDo not settle anything else from those " \
            "words until the owner has changed or confirmed them; propose the change." % d["note"]
    if off:
        text += "\nSuspended with it: %s." % ", ".join(off)
    for x in {x["name"]: x for x in (e, e and lineage.parent(e, h), entry) if x}.values():
        notes.add(Packet(layout.run_dir(x["path"], x["root"])), text, "owner", urgent=True)
        told.append(x["name"])
    return new, told


# --- predictions ---------------------------------------------------------------------------

BUDGET_USD, TIMEOUT_S, WORKERS = 0.25, 120, 6
PROMPT = """You stand in for the owner of a project while they are away. An agent asks the question
below. Say what the owner would answer, going by the charter and the owner's earlier decisions.

Reply with JSON only, no fence:
{"answer": "...", "because": ["D-001"], "settled": true}

- answer: %s
- because: the ids of the earlier decisions your answer follows from; [] if none does.
- settled: true only if the charter or a decision you list really decides this question. That the
  agent recommends something does not settle it. If you are guessing, say false.

## Charter

%s

## Earlier decisions

%s

## The question

%s
"""


def _ask(d, before, charter):
    past = "\n\n".join("%s (%s): %s\nAnswer: %s%s" % (
        b["id"], b["kind"], b["q"], b["a"], "\nNote: " + b["note"] if b["note"] else "")
        for b in before)
    q = [d["q"], d["context"], "Choices: " + " | ".join(d["choices"]) if d["choices"] else "",
         "The agent recommends: %s%s" % (d["recommend"], ", because " + d["why"] if d["why"]
                                         else "") if d["recommend"] else ""]
    form = "one of the choices, word for word, or the owner's own answer if none fits" \
        if d["choices"] else "yes, no, or a short answer in the owner's words"
    return PROMPT % (form, charter or "None yet.", past or "None yet.",
                     "\n\n".join(x for x in q if x))


def verdict(d, answer):
    """``right``, ``wrong``, or ``unclear`` when only a person can tell."""
    if same(d["a"], answer) or same(answer, d["a"]):
        return "right"
    closed = {c.lower() for c in d["choices"]} or set(questions.YES) | {"no", "n"}
    ends = [_line(x).lower().rstrip(".!") for x in (d["a"], answer)]
    return "wrong" if all(x in closed for x in ends) else "unclear"


def predictions(where):
    p, out = os.path.join(where, PREDICTIONS), {}
    if os.path.exists(p):
        for ln in fsutil.read_text(p).splitlines():
            try:
                r = json.loads(ln)
                out[r["id"]] = r
            except (ValueError, KeyError, TypeError):
                continue
    return out


def predict(where, h=None, ask=None, model=None):
    """Predict each decision that has no prediction. Returns (made, failures, cost)."""
    from concurrent.futures import ThreadPoolExecutor
    from . import scribe
    ds, have = load(where), predictions(where)
    cp = os.path.join(where, CHARTER)
    charter = fsutil.read_text(cp) if os.path.exists(cp) else ""
    ask = ask or (lambda prompt: scribe.call_model(prompt, h, BUDGET_USD, TIMEOUT_S, model,
                                                   purpose="predict"))

    def one(d):
        # Only what was decided before this question was answered: not its own round either.
        t = d["key"].split(" ")[1]
        text, cost, err = ask(_ask(d, [b for b in ds if b["key"].split(" ")[1] < t], charter))
        a, b = text.find("{"), text.rfind("}")
        try:
            r = json.loads(text[a:b + 1])
            answer = _line(r["answer"])
        except (ValueError, KeyError, TypeError):
            return None, cost, err or "no answer in the reply"
        ids = {x["id"] for x in ds}
        because = [x for x in r.get("because") or () if x in ids]
        return {"id": d["id"], "t": schema.format_timestamp(clock.now()), "answer": answer,
                "because": because, "settled": r.get("settled") is True and bool(
                    because or charter), "verdict": verdict(d, answer)}, cost, None

    ds = [d for d in ds if d["by"] == "owner"]
    todo = [d for d in ds if d["id"] not in have and len(d["key"].split(" ")) == 3]
    made, bad, total = 0, [], 0.0
    with ThreadPoolExecutor(WORKERS) as ex:
        for d, (r, cost, err) in zip(todo, ex.map(one, todo)):
            total += cost or 0
            if r is None:
                bad.append("%s: %s" % (d["id"], err))
            else:
                fsutil.append_line(os.path.join(where, PREDICTIONS), json.dumps(r))
                made += 1
    return made, bad, total


# --- how it is going -----------------------------------------------------------------------

def report(where):
    """Text: per kind, the decisions, and how predictions did."""
    ds, ps = load(where), predictions(where)
    if not ds:
        return "no decisions recorded"
    rows = [("kind", "decisions", "differed", "settled: right", "wrong", "unclear", "guessed")]
    kinds = sorted({d["kind"] for d in ds})
    for k in kinds + (["all"] if len(kinds) > 1 else []):
        mine = [d for d in ds if k == "all" or d["kind"] == k]
        got = [ps[d["id"]] for d in mine if d["id"] in ps]
        firm = [p["verdict"] for p in got if p["settled"]]
        rows.append((k, len(mine), sum(d["how"] == DIFFERS for d in mine), firm.count("right"),
                     firm.count("wrong"), firm.count("unclear"), len(got) - len(firm)))
    up = [d["id"] for d in ds if d["by"] == PARENT]
    tail = "\n%d answered by a parent packet, %d of them overturned by you" % (
        len(up), sum(d["overturns"] in up for d in ds)) if up else ""
    w = [max(len(str(r[i])) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(str(c).ljust(n) if i == 0 else str(c).rjust(n)
                               for i, (c, n) in enumerate(zip(r, w))) for r in rows) + tail
