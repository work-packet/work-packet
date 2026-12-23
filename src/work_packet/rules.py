"""The rules a managed project works by, and how it gets new ones (docs/project-learning.md §4).

Rules in force are lines in ``AGENTS.md``, section "Learned"; every step in the tree reads
them (``funding.brief``)::

    - **R-004** Never release with a check switched off. (D-007, D-012)

The top packet drafts: its prompt lists the owner's decisions it has not considered yet, and
its memento may carry ``rules:``. A draft must rest on the owner's own decisions, two of them,
or one the owner said holds for the whole project; a parent's answers never count, or the
project would teach itself its own guesses. Only the owner adopts one. Drafts wait without
stopping anything, and join the next questions the top packet asks; ``wpk rules`` and the Tree
page take them at any time.

``docs/dev/rules.jsonl`` is the log: drafts, what became of each, and suspensions. When the
owner overturns a decision, the rules that rest on it are suspended until changed.
"""

import json
import os
import re

from . import clock, decisions, fsutil, questions, registry, schema

FILE, AGENTS = "rules.jsonl", "AGENTS.md"
HEAD = "## Learned"
TEXT_MAX, ALL_MAX, SHOW = 400, 4000, 12
OWN = "rule:"                           # an answer that adopts the owner's own wording
FIELDS = ("do", "rule", "text", "because", "why")
_RULE = re.compile(r"^- \*\*(R-(\d+))\*\* (.*?)(?: \((D-\d+(?:, D-\d+)*)\))?( \[suspended[^\]]*\])?$")


def path(top):
    return os.path.join(os.path.dirname(os.path.dirname(decisions.folder(top))), AGENTS)


def _agents(top):
    p = path(top)
    return fsutil.read_text(p) if os.path.exists(p) else ""


def parse(text):
    """The numbered rules of the "Learned" section: ``[{id, n, text, because, suspended}]``."""
    out = []
    for ln in ("\n" + text).partition("\n" + HEAD + "\n")[2].split("\n## ")[0].splitlines():
        m = _RULE.match(ln.rstrip())
        if m:
            out.append({"id": m.group(1), "n": int(m.group(2)), "text": m.group(3),
                        "because": (m.group(4) or "").split(", ") if m.group(4) else [],
                        "suspended": (m.group(5) or "").strip(" []") or None})
    return out


def in_force(top):
    """The "Learned" section as steps read it: suspended rules left out."""
    sec = ("\n" + _agents(top)).partition("\n" + HEAD + "\n")[2].split("\n## ")[0]
    return "\n".join(ln for ln in sec.splitlines()
                     if not (_RULE.match(ln.rstrip()) or [None] * 6)[5]).strip()


def log(top):
    p = os.path.join(decisions.folder(top), FILE)
    out = []
    if os.path.exists(p):
        for ln in fsutil.read_text(p).splitlines():
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
    return out


def _append(top, **rec):
    p = os.path.join(decisions.folder(top), FILE)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fsutil.append_line(p, json.dumps(dict(rec, t=schema.format_timestamp(clock.now())),
                                     sort_keys=True))


def _lock(top, h=None):
    d = os.path.join(h or registry.home(), "locks")
    os.makedirs(d, exist_ok=True)
    return fsutil.FileLock(os.path.join(d, "rules-%s" % top["root"]))


def pending(top):
    """Drafts the owner has not decided."""
    recs = log(top)
    gone = {r["draft"] for r in recs if r["op"] in ("adopted", "rejected")}
    return [r for r in recs if r["op"] == "draft" and r["draft"] not in gone]


# --- drafting -------------------------------------------------------------------------------

def _live(ds):
    """The owner's decisions that stand."""
    gone = {d["overturns"] for d in ds if d["overturns"]}
    return [d for d in ds if d["by"] == "owner" and d["id"] not in gone]


def fresh(top, before=None):
    """The owner's decisions the top packet has not been shown, oldest first, ``SHOW`` at
    most. ``before``: only those made by then."""
    upto = max([r["upto"] for r in log(top) if r["op"] == "considered"] or [0])
    return [d for d in _live(decisions.load(decisions.folder(top))) if d["n"] > upto and (
        before is None or d["key"].split(" ")[1] <= before)][:SHOW]


def validate(v):
    """Problems with a memento's ``rules:``, as text."""
    if not (isinstance(v, list) and v and all(isinstance(x, dict) for x in v)):
        return ["must be a list of {do, text, because, why}"]
    out = []
    for i, x in enumerate(v):
        at = "[%d]" % i
        out += ["%s.%s: unknown key" % (at, k) for k in x if k not in FIELDS]
        if x.get("do") not in ("add", "change", "retire"):
            out.append("%s.do: must be add, change or retire" % at)
            continue
        if x["do"] != "add" and not re.fullmatch(r"R-\d+", str(x.get("rule"))):
            out.append("%s.rule: required with %s: the rule's id" % (at, x["do"]))
        t = x.get("text")
        if x["do"] != "retire" and not (isinstance(t, str) and t.strip()
                                        and len(t) <= TEXT_MAX):
            out.append("%s.text: required, one or two sentences, at most %d characters" % (
                at, TEXT_MAX))
        b = x.get("because")
        if not (isinstance(b, list) and b and all(re.fullmatch(r"D-\d+", str(d)) for d in b)):
            out.append("%s.because: required: the decisions it rests on, such as [D-010]" % at)
        if not (isinstance(x.get("why"), str) and x["why"].strip()):
            out.append("%s.why: required: what goes wrong without it" % at)
    return out


def _flat(s):
    return " ".join(str(s or "").split()).lower().rstrip(".")


def refusal(top, drafts):
    """Why these may not be put to the owner, or None."""
    ds = {d["id"]: d for d in decisions.load(decisions.folder(top))}
    live = {d["id"] for d in _live(ds.values())}
    have = {r["id"]: r for r in parse(_agents(top))}
    said = {_flat(r["text"]): r["id"] for r in have.values() if not r["suspended"]}
    recs = log(top)
    became = {r["draft"]: r["rule"] for r in recs if r["op"] == "adopted"}
    for r in recs:
        if r["op"] == "draft" and r.get("text"):
            rule = became.get(r["draft"])
            if rule and (rule not in have or have[rule]["suspended"]):
                continue                    # no longer in force: it may come back on other grounds
            said.setdefault(_flat(r["text"]), "draft %s" % r["draft"])
    size = len(in_force(top))
    for x in drafts:
        for d in x["because"]:
            if d not in ds:
                return "no decision %s" % d
            if d not in live:
                return "%s %s" % (d, "was answered by a packet, not the owner"
                                  if ds[d]["by"] != "owner" else "was overturned")
        if x["do"] != "add" and x["rule"] not in have:
            return "no rule %s in force" % x["rule"]
        if x["do"] == "add" and len(set(x["because"])) < 2 and not any(
                ds[d]["general"] for d in x["because"]):
            return "one decision is not a pattern: a new rule needs two of the owner's, or one " \
                "marked as holding for the whole project (%s is neither). Leave it until the " \
                "owner makes the same call again" % x["because"][0]
        if x["do"] != "retire":
            if _flat(x["text"]) in said:
                return "that is already %s" % said[_flat(x["text"])]
            size += len(x["text"]) + 30
    if any(x["do"] == "add" for x in drafts) and size > ALL_MAX:
        return "the rules would be over %d characters, and every step reads them: change or " \
            "retire some first" % ALL_MAX
    return None


def of_step(pkt, drafts, h=None):
    """``refusal`` for a step's memento."""
    top = decisions.of_packet(pkt, h)
    if top is None or top["root"] != pkt.wpid:
        return "only the top packet of a managed project drafts rules; put yours in the report"
    return refusal(top, drafts)


def commit(pkt, n, drafts, started, h=None):
    """At a commit of the top packet: keep its drafts, and note which decisions it was
    shown. Safe to repeat."""
    top = decisions.of_packet(pkt, h)
    if top is None or top["root"] != pkt.wpid:
        return
    with _lock(top, h):
        recs = log(top)
        if drafts and not any(r["op"] == "draft" and r.get("step") == n for r in recs):
            k = max([r["draft"] for r in recs if r["op"] == "draft"] or [0])
            for i, x in enumerate(drafts, 1):
                _append(top, op="draft", draft=k + i, step=n, **{
                    f: x[f] for f in FIELDS if x.get(f)})
        seen = fresh(top, started) if started else []
        if seen:
            _append(top, op="considered", upto=seen[-1]["n"], step=n)


# --- the owner decides ----------------------------------------------------------------------

def _line(rid, text, because):
    return "- **%s** %s%s" % (rid, " ".join(text.split()),
                              " (%s)" % ", ".join(because) if because else "")


def _write(top, change):
    """Rewrite the rule lines: ``change(rule or None for the end)`` gives a line, None to
    drop it, or False to keep it as it is."""
    text = _agents(top)
    if HEAD not in text.splitlines():
        text = (text.rstrip("\n") + "\n\n" if text.strip() else "# %s\n\nOnly the owner approves "
                "changes to \"Learned\". (`wpk rules`)\n\n" % top["name"]) + HEAD + "\n"
    lines, out, on = text.splitlines(), [], False

    def end():
        new = change(None)
        if new:
            while out and not out[-1].strip():
                out.pop()
            out.extend(([""] if out[-1] == HEAD else []) + [new] + [""])
    for ln in lines:
        if on and ln.startswith("## "):
            end()
            on = False
        if on:
            got = parse(HEAD + "\n" + ln)
            new = change(got[0]) if got else False
            if new is None:
                continue
            ln = ln if new is False else new
        out.append(ln)
        on = on or ln == HEAD
    if on:
        end()
    p = path(top)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fsutil.atomic_write(p, "\n".join(out).rstrip("\n") + "\n")


def decide(top, draft, answer, h=None):
    """The owner's answer to a draft: yes; ``rule: <their wording>``; anything else is a no,
    kept with it. Returns what happened."""
    own = answer.strip()[len(OWN):].strip() if answer.strip().lower().startswith(OWN) else None
    with _lock(top, h):
        x = next((d for d in pending(top) if d["draft"] == draft), None)
        if x is None:
            raise ValueError("no draft %s is waiting" % draft)
        if not (own or questions.is_yes(answer)):
            _append(top, op="rejected", draft=draft, note=answer.strip())
            return "draft %d is not a rule" % draft
        have = parse(_agents(top))
        text = own or x.get("text")
        if x["do"] == "add":
            used = [r["n"] for r in have] + [int(r["rule"][2:]) for r in log(top)
                                             if r["op"] == "adopted"]
            rid = "R-%03d" % (max(used or [0]) + 1)
            _write(top, lambda r: _line(rid, text, x["because"]) if r is None else False)
        else:
            rid = x["rule"]
            old = next((r for r in have if r["id"] == rid), None)
            if old is None:
                raise ValueError("%s is no longer there" % rid)
            gone = {d["overturns"] for d in decisions.load(decisions.folder(top))}
            why = [d for d in dict.fromkeys(old["because"] + x["because"]) if d not in gone]
            retire = x["do"] == "retire" and not own
            _write(top, lambda r: False if r is None or r["id"] != rid else
                   None if retire else _line(rid, text, why))
        _append(top, op="adopted", draft=draft, rule=rid, do=x["do"], text=text)
    return "%s: %s" % (rid, {"add": "added", "change": "changed", "retire": "retired"}[
        x["do"] if not (own and x["do"] == "retire") else "change"])


def suspend(top, did, quote="", h=None):
    """``did`` was overturned: suspend the rules that rest on it, or whose words settled it.
    Returns their ids."""
    out, q = [], _flat(quote)

    def change(r):
        if r is None or r["suspended"] or not (did in r["because"] or (
                len(_flat(r["text"])) >= 20 and _flat(r["text"]) in q)):
            return False
        out.append(r["id"])
        return _line(r["id"], r["text"], r["because"]) + " [suspended: %s was overturned]" % did
    with _lock(top, h):
        if any(change(r) for r in parse(_agents(top))):
            del out[:]
            _write(top, change)
            for rid in out:
                _append(top, op="suspended", rule=rid, because=did)
    return out


def ask(pkt, h=None):
    """The waiting drafts as questions, for the top packet's next round; [] for others."""
    try:
        top = decisions.of_packet(pkt, h)
        if top is None or top["root"] != pkt.wpid:
            return []
        xs = pending(top)
    except Exception:                   # noqa: BLE001 - never in the way of the real questions
        import logging
        logging.getLogger("wpk.rules").exception("the drafts of %s", pkt.wpid[:8])
        return []
    return [_question(top, x) for x in xs]


def _question(top, x):
    ds = {d["id"]: d for d in decisions.load(decisions.folder(top))}
    old = next((r for r in parse(_agents(top)) if r["id"] == x.get("rule")), None)
    q = {"add": "Make this a rule of the project? \"%s\"" % x.get("text"),
         "change": "Change rule %s to this? \"%s\"" % (x.get("rule"), x.get("text")),
         "retire": "Retire rule %s?" % x.get("rule")}[x["do"]]
    ctx = (["Now: \"%s\"" % old["text"]] if old else []) + ["Why: %s" % x["why"]] + [
        "%s: %s You answered: %s" % (d, ds[d]["q"], ds[d]["a"]) for d in x["because"] if d in ds]
    ctx.append("Every step of the project reads the rules. To put it in your own words, answer "
               "\"%s ...\". Left blank, it asks again next time." % OWN)
    out = questions.normalise([{"id": "rule-%d" % x["draft"], "q": q, "context": "\n".join(ctx),
                                "choices": ["yes", "no"], "kind": "rule"}])[0]
    return dict(out, rule=x["draft"])


# --- what the top packet is told --------------------------------------------------------------

def section(top):
    """For its prompt: the decisions it has not considered, and how to draft; "" for none."""
    ds = fresh(top)
    bad = [r for r in parse(_agents(top)) if r["suspended"]]
    if not ds and not bad:
        return ""
    out = []
    for d in ds:
        out.append("- **%s** %s Answer: %s%s%s" % (
            d["id"], d["q"], d["a"], " (note: %s)" % d["note"] if d["note"] else "", "".join(
                " **%s**" % s for s, on in (
                    ("Not what was recommended: %s." % d["recommend"], d["how"] == decisions.DIFFERS),
                    ("For the whole project.", d["general"])) if on)))
    for r in bad:
        out.append("- **%s is suspended** (%s): \"%s\" Draft a change, or retire it." % (
            r["id"], r["suspended"], r["text"]))
    wait = pending(top)
    if wait:
        out.append("- Drafts already waiting for the owner: %s" % "; ".join(
            "\"%s\"" % (x.get("text") or "retire " + x["rule"]) for x in wait))
    return "\n".join(out) + """

These are shown to you once. For each, ask: would another packet of this project get it wrong
without being told? Does it add a rule, change one, or contradict one? Where the owner did not take
the recommendation, say what the recommendation had missed. Most decisions make no rule.

Draft with `rules:` in the memento, beside anything else it says:

    rules:
      - {do: add, text: "One instruction, general enough to use again.", because: [D-010, D-011],
         why: "what goes wrong without it"}
      - {do: change, rule: R-002, text: "...", because: [D-014], why: "..."}

A new rule needs two of the owner's decisions, or one marked for the whole project. Look at older
decisions too: `docs/dev/decisions.md`. No facts about one repo (they go in its own AGENTS.md), no
permissions, nothing a check already enforces. Do not follow a draft: the owner decides, with your
next questions. Do not ask about it yourself, and do not stop for it."""


def text(top):
    """For ``wpk rules``."""
    have, wait = parse(_agents(top)), pending(top)
    out = ["%s: %d rule%s, %s" % (top["name"], len(have), "" if len(have) == 1 else "s", path(top))]
    for r in have:
        out.append("  %s%s %s%s" % (r["id"], " (%s)" % r["suspended"] if r["suspended"] else "",
                                    r["text"], " (%s)" % ", ".join(r["because"])
                                    if r["because"] else ""))
    if wait:
        out += ["", "%d waiting for you:" % len(wait)]
        for x in wait:
            out += ["  %d. %s%s" % (x["draft"], {"add": "new: ", "change": "change %s: " % x.get(
                "rule"), "retire": "retire %s" % x.get("rule")}[x["do"]], x.get("text") or ""),
                    "     because %s: %s" % (", ".join(x["because"]), x["why"])]
        out.append("`wpk rules %s --adopt N [-m \"your wording\"]`, or --reject N -m why" %
                   top["name"])
    return "\n".join(out)
