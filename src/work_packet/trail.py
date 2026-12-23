"""How a managed project actually ran, kept with it (docs/project-learning.md §3a).

``docs/dev/data/`` holds raw facts, one JSON object a line, never averages: a question we
think of later can then still be answered from old projects.

- ``steps.jsonl``: every runner step of the tree: cost, tokens, times, model, size.
- ``events.jsonl``: every start, stop, hand-off, request and session of its packets, and
  each version of the charter and the rules (``AGENTS.md``) from when it was first seen.
- ``answers.jsonl``: every question put to the owner, answered or left blank: when it was
  asked and answered, where, and whether the form had the recommendation filled in.

All of it but the file versions comes from the packets' own records, so ``sync`` can run
at any time and only appends. It runs after an answer, when a sub-packet stops, and
before a packet is closed (its folder may go).
"""

import hashlib
import json
import os

from . import clock, fsutil, journal, layout, schema

DIR = "data"
STEPS, EVENTS, ANSWERS = "steps.jsonl", "events.jsonl", "answers.jsonl"
KEEP = ("op", "from", "to", "state", "reason", "step", "attempt", "worker", "session", "source",
        "id", "outcome", "batch", "made", "defer", "via", "why", "delete")
SKIP = ("commit-end",)
STEP = ("start", "end", "harness", "model", "profile", "exit_code", "timed_out", "is_error",
        "cost_usd", "tokens", "context", "duration_s", "api_s", "size", "route", "session_id")


def who(by):
    """``wpk``, ``packet`` (an agent for another packet) or ``owner``: never a name."""
    from . import checkin
    if str(by or "").startswith("parent:"):      # it decided for the owner (upward.py)
        return "packet"
    if checkin.automatic(by):
        return "wpk"
    return "packet" if str(by or "").startswith("packet:") else "owner"


def load(where, name):
    p = os.path.join(where, DIR, name)
    out = []
    if os.path.exists(p):
        for ln in fsutil.read_text(p).splitlines():
            try:
                d = json.loads(ln)
            except ValueError:          # a torn line: its source still has it
                continue
            if isinstance(d, dict) and "key" in d:
                out.append(d)
    return out


def _runs(entries):
    for e in entries:
        d = layout.runs_dir(e["path"])
        try:
            wpids = sorted(w for w in os.listdir(d) if schema.is_wpid(w))
        except OSError:
            continue
        for w in wpids:
            yield e["name"], w, os.path.join(d, w)


def _steps(name, w, run):
    try:
        dirs = sorted(os.listdir(os.path.join(run, "steps")))
    except OSError:
        return
    for n in dirs:
        try:
            with open(os.path.join(run, "steps", n, "meta.json"), encoding="utf-8") as fp:
                m = json.load(fp)
        except (OSError, ValueError):
            continue
        if isinstance(m, dict) and m.get("end"):      # a running step comes with the next sync
            yield dict({"key": "%s:%s" % (w, n), "packet": name, "step": m.get("step"),
                        "attempt": m.get("attempt"), "failed": ".failed-" in n},
                       **{k: m[k] for k in STEP if m.get(k) is not None})


def _events(name, w, recs):
    for i, r in enumerate(recs):
        if r.get("type") in SKIP:
            continue
        d = r.get("decision") if isinstance(r.get("decision"), dict) else {}
        src = dict(r, **{k: d[k] for k in ("state", "reason", "worker") if d.get(k)})
        yield dict({"key": "%s:%d" % (w, i), "t": r.get("t"), "packet": name,
                    "type": r.get("type"), "by": who(r["by"]) if r.get("by") else None},
                   **{k: src[k] for k in KEEP if src.get(k) is not None})


def _answers(name, w, recs):
    from . import decisions
    asked = None
    for r in recs:
        st = (r.get("decision") or {}).get("state") if isinstance(r.get("decision"), dict) else None
        if st:
            asked = r.get("t") if st == "NEEDS_INPUT" else None
        qs = r.get("questions")
        if r.get("type") != "handoff" or not isinstance(qs, list):
            continue
        ans = r.get("answers") if isinstance(r.get("answers"), dict) else {}
        for q in qs:
            if not isinstance(q, dict) or not q.get("id"):
                continue
            a = ans.get(q["id"])
            a = a if isinstance(a, str) and a.strip() else None
            yield {"key": "%s %s %s" % (w, r["t"], q["id"]), "packet": name, "asked": asked,
                   "answered": r["t"], "by": who(r.get("by")), "via": r.get("via"),
                   "preset": q["id"] in r["preset"] if isinstance(r.get("preset"), list)
                   else None, "together": len(qs), "note": bool(r.get("note")),
                   "kind": q.get("kind"), "weight": q.get("weight"),
                   "recommend": q.get("recommend"), "answer": a,
                   "general": q["id"] in (r.get("general") or ()),
                   "how": decisions.answered(q, a, r.get("taken") or ()) if a else "left blank",
                   "starts_work": bool(q.get("request") or q.get("plan")),
                   "grants": bool(q.get("grants") or q.get("lands")), "sets": bool(q.get("sets"))}
        asked = None


def _versions(where, old):
    """An event for each project file that is new or changed since the last look."""
    last = {}
    for e in old:
        if e.get("type") == "file":
            last[e["file"]] = e["sha"]
    home = os.path.dirname(os.path.dirname(where))        # <home>/docs/dev
    for f in (os.path.join(where, "charter.md"), os.path.join(home, "AGENTS.md")):
        if not os.path.exists(f):
            continue
        text, name = fsutil.read_text(f), os.path.basename(f)
        sha = hashlib.sha256(text.encode()).hexdigest()[:16]
        if last.get(name) != sha:
            t = schema.format_timestamp(clock.now())
            yield {"key": "file:%s:%s:%s" % (name, sha, t), "t": t, "type": "file",
                   "file": name, "sha": sha, "text": text}


def sync(entries, where):
    """Append what ``data/`` lacks; the caller holds the project's lock. Returns how many."""
    d = os.path.join(where, DIR)
    os.makedirs(d, exist_ok=True)
    new = {STEPS: [], EVENTS: [], ANSWERS: []}
    for name, w, run in _runs(entries):
        jp = os.path.join(run, "journal.jsonl")
        recs = journal.read(jp).records if os.path.exists(jp) else []
        new[STEPS] += _steps(name, w, run)
        new[EVENTS] += _events(name, w, recs)
        new[ANSWERS] += _answers(name, w, recs)
    n = 0
    for f, rows in new.items():
        old = load(where, f)
        have = {x["key"] for x in old}
        rows = [x for x in rows if x["key"] not in have]
        rows.sort(key=lambda x: x.get("t") or x.get("answered") or x.get("end") or "")
        if f == EVENTS:
            rows += _versions(where, old)
        if rows:
            p = os.path.join(d, f)
            text = fsutil.read_text(p) if os.path.exists(p) else ""
            if text and not text.endswith("\n"):
                text += "\n"
            fsutil.atomic_write(p, text + "".join(json.dumps(x, sort_keys=True) + "\n"
                                                  for x in rows))
        n += len(rows)
    return n


# --- a first reading of it ----------------------------------------------------------------

def _hours(a, b):
    return (schema.parse_timestamp(b) - schema.parse_timestamp(a)).total_seconds() / 3600


def waits(events):
    """How long each stop that needed the owner lasted: ``[(packet, state, hours)]``;
    hours is None while it still does."""
    out, open_ = [], {}
    for e in sorted((e for e in events if e.get("t")), key=lambda e: e["t"]):
        p = e.get("packet")
        if e.get("type") == "commit-begin":
            open_.pop(p, None)
            if e.get("state") in ("NEEDS_INPUT", "FAILED", "COMPLETED"):
                open_[p] = (e["state"], e["t"])
        elif e.get("type") == "handoff" or e.get("op") in ("resume", "reopen", "closed",
                                                                  "done"):
            if p in open_ and e.get("by") == "owner":
                st, t = open_.pop(p)
                out.append((p, st, _hours(t, e["t"])))
            else:
                open_.pop(p, None)
    return out + [(p, st, None) for p, (st, _) in sorted(open_.items())]


def _median(xs):
    xs = sorted(xs)
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def report(where, top):
    """A few lines on cost, questions and waiting. The data can answer much more."""
    steps, events, asks = (load(where, f) for f in (STEPS, EVENTS, ANSWERS))
    asks = [a for a in asks if a.get("kind") != "rule"]     # wpk's own (rules.py)
    if not steps:
        return "no runner steps recorded"
    cost = sum(s.get("cost_usd") or 0 for s in steps)
    lead = sum(s.get("cost_usd") or 0 for s in steps if s["packet"] == top)
    out = ["%d packets, %d runner steps, $%.2f (%s: %.0f%%); your own sessions are not counted" % (
        len({s["packet"] for s in steps}), len(steps), cost, top, 100 * lead / cost if cost else 0)]
    if asks:
        out.append("%d questions, %.0f per $100: %d asked to start work, %d left blank" % (
            len(asks), 100 * len(asks) / cost if cost else 0, sum(a["starts_work"] for a in asks),
            sum(a["answer"] is None for a in asks)))
    ws = waits(events)
    for st, what in (("NEEDS_INPUT", "for an answer"), ("COMPLETED", "finished, until you acted"),
                     ("FAILED", "after a failure")):
        hs = [h for _, s, h in ws if s == st and h is not None]
        left = sum(s == st and h is None for _, s, h in ws)
        if hs:
            out.append("waited %s: %d times, median %.1f h, longest %.1f h" % (
                what, len(hs), _median(hs), max(hs)))
        if left:
            out.append("still waiting %s: %d" % (what, left))
    acts = [e for e in events if e.get("by") == "packet"]
    ok = sum(e.get("op") == "done" for e in acts)
    back = sum(e.get("type") == "handoff" and bool(e.get("batch")) for e in acts)
    if ok or back:
        out.append("parents accepted %d and returned %d; you reopened %d finished packets" % (
            ok, back, sum(e.get("op") == "reopen" and e.get("by") == "owner" for e in events)))
    return "\n".join(out)
