"""Questions a step asks with ``ask:`` and the answers that come back (docs/interaction.md §2-3)."""

import json

from . import schema

YES = ("yes", "y", "true", "ok", "approve", "approved", "grant", "granted")
QUESTION_FIELDS = ("id", "q", "context", "premise", "recommend", "why", "choices", "tradeoffs",
                   "weight", "grants", "request", "sets", "plan", "lands", "kind")
PLAN_FIELDS = ("item", "to", "repo")
LAND_FIELDS = ("repo", "into")
TEXT_FIELDS = ("context", "premise", "why")        # optional prose that explains a question
WEIGHTS = ("decide", "confirm")
SETS_KEYS = ("step_budget_usd", "step_timeout", "step_context_tokens", "sizes", "job_hours",
             "job_cores", "fund_usd")
FUND = "fund_usd"               # not a setting: money for the project's gate (funding.py)


def validate(ask):
    """Problems with an ``ask:`` value: a non-empty string or a list of questions."""
    P = schema.Problem
    if isinstance(ask, str):
        return [] if ask.strip() else [P("ask", "must be a non-empty string (the question)")]
    if not isinstance(ask, list) or not ask:
        return [P("ask", "must be a non-empty string (the question) or a list of questions")]
    out, seen = [], set()
    for i, q in enumerate(ask):
        w = "ask[%d]" % i
        if not isinstance(q, dict):
            out.append(P(w, "must be a mapping with id and q"))
            continue
        for k in q:
            if k not in QUESTION_FIELDS:
                out.append(P("%s.%s" % (w, k), "unknown key"))
        qid = q.get("id")
        if not schema.is_name(qid):
            out.append(P(w + ".id", "required; must match [a-z0-9][a-z0-9_-]*"))
        elif qid in seen:
            out.append(P(w + ".id", "duplicate id %r" % qid))
        else:
            seen.add(qid)
        if not isinstance(q.get("q"), str) or not q["q"].strip():
            out.append(P(w + ".q", "required; the question as a non-empty string"))
        if "recommend" in q and not isinstance(q["recommend"], (str, int, float, bool)):
            out.append(P(w + ".recommend", "must be a string"))
        for k in TEXT_FIELDS:
            if k in q and not (isinstance(q[k], str) and q[k].strip()):
                out.append(P("%s.%s" % (w, k), "must be a non-empty string"))
        if "weight" in q and q["weight"] not in WEIGHTS:
            out.append(P(w + ".weight", "must be one of: %s" % ", ".join(WEIGHTS)))
        if "kind" in q and not schema.is_name(q["kind"]):
            out.append(P(w + ".kind", "one word: what the question is about, e.g. interface"))
        if "tradeoffs" in q:
            out += _validate_tradeoffs(q["tradeoffs"], q.get("choices"), w + ".tradeoffs")
        for k in ("choices", "grants"):
            v = q.get(k)
            if v is not None and not (isinstance(v, list) and v and
                                      all(isinstance(x, str) and x.strip() for x in v)):
                out.append(P("%s.%s" % (w, k), "must be a non-empty list of strings"))
        if "request" in q and not schema.is_name(q["request"]):
            out.append(P(w + ".request", "must name a brief, state/requests/<id>.md"))
        if "sets" in q:
            out += _validate_sets(q["sets"], q.get("choices"), w + ".sets")
            if q.get("weight") == "confirm" and FUND in json.dumps(q["sets"], default=str):
                out.append(P(w + ".weight", "money is a decision, not something to confirm"))
        if "plan" in q:
            out += _validate_plan(q["plan"], w + ".plan")
            if q.get("choices"):
                out.append(P(w + ".plan", "goes with a yes-or-no question, without choices"))
        if "lands" in q:
            out += _validate_lands(q["lands"], w + ".lands")
            if q.get("choices"):
                out.append(P(w + ".lands", "goes with a yes-or-no question, without choices"))
            if q.get("weight") == "confirm":
                out.append(P(w + ".weight", "a push to a shared branch is a decision, not "
                             "something to confirm"))
    return out


def _validate_lands(lands, w):
    """``lands``: the branches a yes lets this packet merge checked work into, and push:
    ``[{repo, into}]`` (``landing.py``)."""
    P = schema.Problem
    if not isinstance(lands, list) or not lands:
        return [P(w, "must be a list of {repo, into}")]
    out = []
    for i, x in enumerate(lands):
        at = "%s[%d]" % (w, i)
        if not isinstance(x, dict):
            out.append(P(at, "must be a mapping with repo and into"))
            continue
        out += [P("%s.%s" % (at, k), "unknown key") for k in x if k not in LAND_FIELDS]
        for k, what in (("repo", "the repo's URL"), ("into", "the branch, such as main")):
            if not (isinstance(x.get(k), str) and x[k].strip()):
                out.append(P("%s.%s" % (at, k), "required; " + what))
    return out


def _validate_plan(plan, w):
    """``plan``: the work a yes lets later steps send to other packets without
    asking again: ``[{item, to, repo}]`` (docs/sub-packets.md §3)."""
    P = schema.Problem
    if not isinstance(plan, list) or not plan:
        return [P(w, "must be a list of {item, to, repo}")]
    out = []
    for i, x in enumerate(plan):
        at = "%s[%d]" % (w, i)
        if not isinstance(x, dict):
            out.append(P(at, "must be a mapping with item and to"))
            continue
        out += [P("%s.%s" % (at, k), "unknown key") for k in x if k not in PLAN_FIELDS]
        if isinstance(x.get("item"), (bool, type(None))) or not isinstance(
                x["item"], (str, int, float)) or not str(x["item"]).strip():
            out.append(P(at + ".item", "required; the outline item's id, such as 2a"))
        if not schema.is_name(x.get("to")):
            out.append(P(at + ".to", "required; the packet that does it, a project name"))
        rs = x.get("repo")
        if rs is not None and not (isinstance(rs, list) and rs and all(
                isinstance(r, str) and r.strip() for r in rs)):
            out.append(P(at + ".repo", "must be a list of the URLs or paths it clones"))
    return out


def _validate_tradeoffs(t, choices, w):
    """``tradeoffs``: ``{answer: what it costs or rules out}``, keyed by ``choices``
    (or yes / no for a question without them)."""
    P = schema.Problem
    if not isinstance(t, dict) or not t:
        return [P(w, "must be a mapping of answers to what each costs or rules out")]
    keys = [str(c) for c in choices] if isinstance(choices, list) and choices else ["yes", "no"]
    out = []
    for k, v in t.items():
        if str(k) not in keys:
            out.append(P("%s.%s" % (w, k), "not an answer; use one of: %s" % ", ".join(keys)))
        elif not (isinstance(v, str) and v.strip()):
            out.append(P("%s.%s" % (w, k), "must be a non-empty string"))
    return out


def _by_choice(sets, choices):
    """True when ``sets`` is keyed by answers (``{choice: {key: value}}``)."""
    return (isinstance(sets, dict) and bool(sets) and isinstance(choices, list)
            and all(k in choices and isinstance(v, dict) for k, v in sets.items()))


def _validate_sets(sets, choices, w):
    """``sets``: settings a yes applies, ``{key: value}``, or ``{choice: {key: value}}``
    applied when that choice is the answer. Keys: ``SETS_KEYS``."""
    P = schema.Problem
    if not isinstance(sets, dict) or not sets:
        return [P(w, "must be a mapping of settings, or of choices to settings")]
    out = []
    for when, vals in (sets.items() if _by_choice(sets, choices) else [(None, sets)]):
        at = w if when is None else "%s.%s" % (w, when)
        if not vals:
            out.append(P(at, "must set something"))
        for k in vals:
            if k not in SETS_KEYS:
                out.append(P("%s.%s" % (at, k), "cannot be set by an answer; settable: %s"
                             % ", ".join(SETS_KEYS)))
        out += [P("%s.%s" % (at, p.field), p.msg)
                for p in schema._validate_limits({k: v for k, v in vals.items()
                                                  if k in SETS_KEYS and k not in (
                                                      "sizes", "job_hours", "job_cores", FUND)})]
        out += [P("%s.%s" % (at, p.field), p.msg) for p in schema._validate_project_sched(
            {k: v for k, v in vals.items() if k in ("job_hours", "job_cores")})]
        v = vals.get(FUND)
        if FUND in vals and (isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0):
            out.append(P("%s.%s" % (at, FUND), "must be dollars, more than 0"))
        if "sizes" in vals:
            out += [P("%s.%s" % (at, p.field), p.msg)
                    for p in schema._validate_project_sched({"sizes": vals["sizes"]})]
    return out


def _text(v):
    if isinstance(v, bool):
        return "yes" if v else "no"
    return None if v is None else str(v)


def normalise(ask):
    """``ask:`` as a list of ``{id, q, context, premise, recommend, why, choices, tradeoffs,
    weight, grants, request, sets, plan, lands, kind}``; [] for None. ``sets`` becomes ``{answer: {key:
    value}}``, with ``"yes"`` for a plain mapping."""
    if ask is None:
        return []
    if isinstance(ask, str):
        return [{"id": "q1", "q": " ".join(ask.split()), "context": None, "premise": None,
                 "recommend": None, "why": None, "choices": [], "tradeoffs": {},
                 "weight": "decide", "grants": [], "request": None, "sets": {}, "plan": [], "lands": [],
                 "kind": None}]
    return [{"id": q["id"], "q": q["q"].strip(),
             **{k: (q.get(k) or "").strip() or None for k in TEXT_FIELDS},
             "recommend": _text(q.get("recommend")),
             "choices": list(q.get("choices") or []),
             "tradeoffs": {str(k): v.strip() for k, v in (q.get("tradeoffs") or {}).items()},
             "weight": q.get("weight") or "decide", "grants": list(q.get("grants") or []),
             "request": q.get("request"), "sets": _sets(q.get("sets"), q.get("choices")),
             "plan": [{"item": str(x["item"]).strip(), "to": x["to"],
                       "repo": [r.strip() for r in x.get("repo") or ()]}
                      for x in q.get("plan") or ()],
             "lands": [{k: x[k].strip() for k in LAND_FIELDS} for x in q.get("lands") or ()],
             "kind": q.get("kind")}
            for q in ask]


def _sets(sets, choices):
    if not sets:
        return {}
    if _by_choice(sets, choices):
        return {k: dict(v) for k, v in sets.items()}
    return {"yes": dict(sets)}


def summary(qs):
    """The one-line ``status.reason`` for a list of questions."""
    first = " ".join(qs[0]["q"].split())
    return first if len(qs) == 1 else "%d questions: %s" % (len(qs), first)


def is_yes(text):
    return isinstance(text, str) and text.strip().lower().rstrip(".!") in YES


def of_packet(pkt):
    """The open questions of a ``NEEDS_INPUT`` packet, from its committed memento; else []."""
    from . import frontmatter
    try:
        meta, _ = pkt.load_status()
        if meta.get("state") != "NEEDS_INPUT":
            return []
        fm, _ = pkt.load_memento()
    except (OSError, frontmatter.FrontMatterError):
        return []
    qs = normalise((fm or {}).get("ask"))
    if not qs and meta.get("reason"):          # asked by an older wpk: the reason is the question
        qs = normalise(meta["reason"])
    from . import rules
    return qs + rules.ask(pkt)                 # drafts of the project's rules wait for a round


def fill(qs, answers, take_recommendations=False):
    """``answers`` with every unanswered question filled from its recommendation, if asked."""
    out = {k: v for k, v in (answers or {}).items() if isinstance(v, str) and v.strip()}
    if take_recommendations:
        for q in qs:
            if q["id"] not in out and q.get("recommend"):
                out[q["id"]] = q["recommend"]
    return out


def requests(qs, answers):
    """Request ids to send: the ``request`` of every question answered yes
    (docs/delegation.md §3)."""
    return [q["request"] for q in qs if q.get("request") and is_yes(answers.get(q["id"]))]


def sets(qs, answers):
    """Settings to apply: for every question, the ``sets`` entry its answer picks
    (``"yes"``: any yes; else the choice, ignoring case). Later questions win."""
    out = {}
    for q in qs:
        a = answers.get(q["id"])
        if not isinstance(a, str):
            continue
        for when, vals in (q.get("sets") or {}).items():
            if (is_yes(a) if when == "yes" else a.strip().lower() == when.strip().lower()):
                out.update(vals)
    return out


def describe_sets(q):
    """``sets`` as text for the owner: ``step_budget_usd 5.0`` or
    ``"raise budget" sets step_budget_usd 5.0``."""
    def kv(vals):
        return ", ".join("%s %s" % (k, v) for k, v in vals.items())
    s = q.get("sets") or {}
    if list(s) == ["yes"] and "yes" not in (q.get("choices") or []):
        return "yes sets " + kv(s["yes"])
    return "; ".join('"%s" sets %s' % (w, kv(v)) for w, v in s.items())


def describe_plan(q):
    """What a yes to ``plan`` lets the packet do, for the owner; "" without one."""
    if not q.get("plan"):
        return ""
    return "yes lets it start without asking again: %s" % "; ".join("%s in %s%s" % (
        x["item"], x["to"], " (from %s)" % ", ".join(x["repo"]) if x["repo"] else "")
        for x in q["plan"])


def describe_lands(q):
    """What a yes to ``lands`` lets the packet do, for the owner; "" without one."""
    if not q.get("lands"):
        return ""
    return "yes lets it merge the work once checked, and push, without asking again: %s" % \
        "; ".join("%s into %s" % (x["repo"], x["into"]) for x in q["lands"])


def gate(qs, answers):
    """The gate a yes with ``fund_usd`` pays for: the question's id."""
    for q in qs:
        if q["id"] in answers and FUND in sets([q], answers):
            return q["id"]
    return None


def approved(records):
    """``{(item, to): repos}`` the owner's answers allow, from a journal. A later
    answer about the same item that is not a yes takes it back."""
    out = {}
    for r in records:
        if r.get("type") != "handoff":
            continue
        answers = r.get("answers") or {}
        for q in r.get("questions") or ():
            for x in q.get("plan") or ():
                k = (x["item"], x["to"])
                if is_yes(answers.get(q.get("id"))):
                    out[k] = list(x.get("repo") or ())
                elif q.get("id") in answers:
                    out.pop(k, None)
    return out


def as_text(q):
    """One question as plain-text lines, everything it says (``wpk show``, ``wpk resolve``)."""
    out = ["%s%s: %s" % (q["id"], " (confirm)" if q["weight"] == "confirm" else "", q["q"])]
    for k, label in (("context", "context"), ("premise", "rests on")):
        if q[k]:
            out += ["    %s:" % label] + ["      " + ln for ln in q[k].splitlines()]
    for w, t in q["tradeoffs"].items():
        out.append("    if %s: %s" % (w, t))
    extra = []
    if q["recommend"]:
        extra.append("recommend: %s%s" % (q["recommend"], " (%s)" % q["why"] if q["why"] else ""))
    if q["choices"]:
        extra.append("choices: %s" % " / ".join(q["choices"]))
    if q["grants"]:
        extra.append("yes grants: %s" % ", ".join(q["grants"]))
    if q.get("sets"):
        extra.append(describe_sets(q))
    if q.get("plan"):
        extra.append(describe_plan(q))
    if q.get("lands"):
        extra.append(describe_lands(q))
    if q.get("request"):
        extra.append("yes sends request %s (state/requests/%s.md)" % (q["request"], q["request"]))
    if extra:
        out.append("    " + "; ".join(extra))
    return out


def grants(qs, answers):
    """Tools to allow: the ``grants`` of every question answered yes."""
    out = []
    for q in qs:
        if q["grants"] and is_yes(answers.get(q["id"])):
            out += [t for t in q["grants"] if t not in out]
    return out
