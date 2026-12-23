"""The money a managed project may spend, gate by gate (docs/managed-trees.md §6).

The owner adds to one envelope for the top packet and everything under it; it never
resets. ``docs/dev/funding.jsonl`` has a line per addition: ``wpk fund``, or a yes to a
question whose ``sets`` has ``fund_usd``. A project with no such file has no envelope.

- A sub-packet's step starts only if its estimate fits in what is left after the steps
  now running, with one step's worth kept for the top packet.
- The top packet may go ``OVER`` of the gate beyond it, to say where things stand and ask.
- Running steps finish. Waiting ones keep their state, so adding money is all it takes.
- The top packet gets a note when ``report_at`` is reached, and when work first stops.

Spend is what runner steps report, those of packets since closed included (``trail.py``).
Nothing is charged for the owner's own sessions.
"""

import json
import logging
import os
from dataclasses import dataclass, field

from . import clock, decisions, fsutil, lineage, registry, schema, trail

FILE = "funding.jsonl"
REPORT, OVER, DEFAULT_STEP, HISTORY = 2 / 3, 0.10, 1.0, 10
log = logging.getLogger("wpk.funding")


@dataclass
class Fund:
    top: str                        # the managed packet's name
    gate: str
    granted: float                  # everything added so far
    last: float                     # the latest gate's money
    spent: float                    # since the first addition, plus what it said was spent
    report_at: float                # spent, when the top packet should report
    costs: dict = field(default_factory=dict)      # packet name -> its steps' costs
    reserved: float = 0.0

    @property
    def left(self):
        return self.granted - self.spent

    def estimate(self, name):
        """The packet's next step: the dearer end of its last steps, else of the tree's."""
        xs = self.costs.get(name) or [c for v in self.costs.values() for c in v]
        xs = sorted(xs[-HISTORY:])
        return xs[min(len(xs) - 1, int(0.75 * len(xs)))] if xs else DEFAULT_STEP

    def refusal(self, name):
        """Why ``name``'s next step may not start, or None."""
        free = self.left - self.reserved
        if name == self.top:
            if free + OVER * self.last > 0:
                return None
            return "%s; `wpk fund %s <usd>` adds to it" % (self.text(), self.top)
        need = self.estimate(name) + self.estimate(self.top)
        if free >= need:
            return None
        return "%s%s; its next step needs about $%.2f, with $%.2f kept for %s to report. " \
            "`wpk fund %s <usd>` adds to it" % (
                self.text(), ", $%.2f of it held by running steps" % self.reserved
                if self.reserved else "", self.estimate(name), self.estimate(self.top),
                self.top, self.top)

    def reserve(self, name):
        self.reserved += self.estimate(name)

    def text(self):
        return "gate %s: $%.2f spent of $%.2f, $%.2f left" % (
            self.gate, self.spent, self.granted, self.left)


def _path(top):
    return os.path.join(decisions.folder(top), FILE)


def grants(top):
    p = _path(top)
    out = []
    if os.path.exists(p):
        for ln in fsutil.read_text(p).splitlines():
            if ln.strip():
                out.append(json.loads(ln))      # a broken file must not read as no limit
    return out


def _costs(top, family):
    """``{packet: [cost, ...]}``, oldest first, and the total: live records, and for
    packets that are gone what ``trail`` kept."""
    from .sched import budget
    rows = [(r.end or "", r.project, r.cost) for r in budget.ledger(family)]
    live = {e["name"] for e in family}
    rows += [(s.get("end") or "", s["packet"], s.get("cost_usd"))
             for s in trail.load(decisions.folder(top), trail.STEPS) if s["packet"] not in live]
    out = {}
    for _, name, c in sorted(rows, key=lambda r: r[0]):
        if c:
            out.setdefault(name, []).append(float(c))
    return out, sum(sum(v) for v in out.values())


def state(top, family=None, h=None):
    """The ``Fund`` of a managed packet's entry, or None without an envelope."""
    gs = grants(top)
    if not gs:
        return None
    costs, total = _costs(top, family or decisions.family(top, h))
    return Fund(top=top["name"], gate=gs[-1]["gate"], granted=sum(g["usd"] for g in gs),
                last=gs[-1]["usd"], spent=total - gs[0]["base"], report_at=gs[-1]["report_at"],
                costs=costs)


def add(top, usd, gate=None, spent=0.0, report_at=None, how="wpk fund", h=None):
    """The owner adds ``usd``. ``spent``: how much of a first gate was spent before this.
    ``report_at``: dollars of this gate, default two thirds. Returns the new ``Fund``."""
    if not (isinstance(usd, (int, float)) and not isinstance(usd, bool) and usd > 0):
        raise ValueError("the amount must be more than 0")
    old = grants(top)
    was = state(top, h=h)
    if spent and old:
        raise ValueError("spent= is for the first gate only")
    rec = {"t": schema.format_timestamp(clock.now()), "by": "owner", "usd": float(usd),
           "gate": gate or (old[-1]["gate"] if old else "1"), "how": how}
    if not old:
        rec["base"] = _costs(top, decisions.family(top, h))[1] - float(spent)
    before = was.granted if was else 0.0
    rec["report_at"] = before + (float(report_at) if report_at is not None else REPORT * usd)
    p = _path(top)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fsutil.append_line(p, json.dumps(rec, sort_keys=True))
    from . import ptree
    ptree.funded(top, h)                # a thawed project goes on
    return state(top, h=h)


# --- for the scheduler ----------------------------------------------------------------------

def of_projects(projs, h=None):
    """``{project name: Fund}`` for every packet in a funded tree; ``projs``:
    ``queue.projects()``. A file that cannot be read stops its tree, not the pool."""
    tops = [p.entry for p in projs.values() if getattr(p, "managed", False)
            and os.path.exists(_path(p.entry))]
    if not tops:
        return {}
    from . import checkin
    tree, out = checkin._Tree(h), {}
    for top in tops:
        fam = tree.family(top)
        if tree.lost:                   # under packets since closed
            from . import ptree
            was = ptree.known(top)
            have = {e["name"] for e in fam}
            fam += [x for w, es in tree.lost.items() if w in was for e in es
                    for x in tree.family(e) if x["name"] not in have]
        try:
            f = state(top, fam, h)
        except Exception as ex:             # noqa: BLE001
            log.exception("reading %s", _path(top))
            f = "cannot read %s (%s)" % (_path(top), ex)
        for e in fam:
            if e["name"] == top["name"] or e["name"] not in out:
                out[e["name"]] = f
    return out


def _mark(top, h):
    return os.path.join(h or registry.home(), "checkins", "fund-%s.json" % top["root"])


def tell(funds, stopped, projs, h=None):
    """Tell each top packet, once per addition, that it is time to report or that work
    has stopped. ``stopped``: names of packets the envelope held back in this pass."""
    from . import layout, notes
    from .packet import Packet
    done = set()
    for f in funds.values():
        if not isinstance(f, Fund) or f.top in done:
            continue
        done.add(f.top)
        held = sorted(n for n in stopped if funds.get(n) is f and n != f.top)
        what = "out" if held else "report" if f.spent >= f.report_at else None
        if what is None:
            continue
        top = projs[f.top].entry
        try:
            with open(_mark(top, h), encoding="utf-8") as fp:
                m = json.load(fp)
        except (OSError, ValueError):
            m = {}
        said = m.get("said", []) if m.get("granted") == f.granted else []
        if what in said or "out" in said:
            continue
        if what == "out":
            text = "Work has stopped for lack of money: %s. Waiting: %s." % (
                f.text(), ", ".join(held))
        else:
            text = "Time to report on the budget: %s." % f.text()
        text += "\nWork out what this gate still needs and what it will cost, going by what " \
            "its packets have cost so far. Write it in the plan. %s Do not start new work to " \
            "save money, and do not lower what the gate asks for." % (
                "Ask the owner for the rest, with `sets: {fund_usd: N}`." if what == "out" else
                "If it will not fit, ask the owner now for the rest, with `sets: {fund_usd: N}`; "
                "if it will, go on.")
        notes.add(Packet(layout.run_dir(top["path"], top["root"])), text, "wpk",
                  kind="sub", src="budget", urgent=True)
        os.makedirs(os.path.dirname(_mark(top, h)), exist_ok=True)
        fsutil.atomic_write(_mark(top, h), json.dumps({"granted": f.granted,
                                                       "said": said + [what]}))


# --- for the steps ---------------------------------------------------------------------------

CHARTER_CAP = 8000


def rules(top):
    """The rules in force: ``AGENTS.md``'s "Learned" section, without suspended ones."""
    from . import rules as r
    return r.in_force(top)


LEAD = """You run this project for its owner. The charter below says what it is for and what you may
decide. When the charter or an approved rule settles a question, act on it and cite the line in
your summary; "it was recommended" settles nothing. Anything else is the owner's: ask.

To open the next gate, ask one question: what it delivers, how you will show it, what it will cost
and why. Give it `plan:`, naming every packet the gate needs, and `sets: {fund_usd: N}`. A yes
funds it and lets you start those packets without asking again. Do not ask again for permission
to start what a yes has named."""
PART = """You run part of this project, with sub-packets of your own. The charter below says what the
project is for and what may be decided without its owner."""


def brief(entry, h=None):
    """What a step in a managed tree is told: ``[(title, text, cap)]``."""
    top = decisions.head(entry, h)
    if top is None:
        return []
    where, out = decisions.folder(top), []
    mine = top["name"] == entry["name"]
    if mine or lineage.subs(entry, h):
        f = state(top, h=h)
        text = (LEAD if mine else PART) + ("\n\nBudget: %s." % f.text() if f else "")
        p = os.path.join(where, decisions.CHARTER)
        if os.path.exists(p):
            text += "\n\n(%s)\n\n%s" % (p, fsutil.read_text(p))
        out.append(("The project you run" if mine else "The project this is part of", text,
                    CHARTER_CAP))
        from . import upward
        out.append(("Waiting for your decision", upward.section(entry, h), CHARTER_CAP))
        if mine:
            from . import rules as r
            out.append(("The owner's decisions, to learn from", r.section(top), CHARTER_CAP))
    sec = rules(top)
    if sec:
        out.append(("The project's rules (approved by the owner)",
                    sec + "\n\nIf one no longer fits, stop and propose a change to it.", 4096))
    return out
