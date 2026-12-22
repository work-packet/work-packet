"""A managed project's money, gate by gate (docs/managed-trees.md §6)."""

import json
import os

import pytest

from test_decisions import _asks, _pkt, tree       # noqa: F401 - a fixture
from test_trail import _step

from work_packet import actions, checkin, cli, decisions, executor, funding, notes, questions, registry
from work_packet.sched import config as sconfig
from work_packet.sched import gates, queue
from work_packet.sched.dispatcher import Dispatcher


def _ready(*names):
    for n in names:
        p = _pkt(n)
        meta, body = p.load_status()
        meta.update(state="RUNNABLE", reason=None)
        p.save_status(meta, body)
        with open(p.memento_path, "w") as fp:
            fp.write("Go on.\n")


def _plan(only=None):
    d = Dispatcher()
    items, ctx = d.context()
    start, why = gates.plan(items, ctx, queue.order)
    return {i.project for i in start}, {k[0]: r for k, r in why.items()}, ctx


def test_no_envelope_no_limit(tree):                                # noqa: F811
    _step("kid", 1, 500.0)
    _ready("boss", "kid", "other")
    got, why, ctx = _plan()
    assert ctx.funds == {} and not any(r.code == "fund" for r in why.values())
    assert cli.main(["fund", "other"]) != 0


def test_a_sub_waits_and_money_lets_it_go(tree, capsys):            # noqa: F811
    boss = registry.get("boss")
    _step("kid", 1, 4.0)
    assert cli.main(["fund", "boss", "10", "--gate", "v1", "--spent", "4"]) == 0
    assert "gate v1: $4.00 spent of $10.00, $6.00 left; it reports at $6.67" in \
        capsys.readouterr().out
    _ready("kid", "other")
    got, why, _ = _plan()
    assert "kid" not in got and why["kid"].code == "fund"           # 6 < 4 + 4 kept for boss
    assert "wpk fund boss" in why["kid"].text and "other" in got
    assert _pkt("kid").load_status()[0]["state"] == "RUNNABLE"      # it just waits
    assert cli.main(["fund", "boss", "5"]) == 0
    assert "kid" in _plan()[0]
    f = funding.state(boss)
    assert (f.granted, f.gate, f.spent) == (15.0, "v1", 4.0)


def test_running_steps_hold_their_estimate(tree):                   # noqa: F811
    _step("kid", 1, 2.0)
    _step("boss", 1, 1.0)
    f = funding.add(registry.get("boss"), 5)
    assert f.spent == 0 and f.refusal("kid") is None
    f.reserve("kid")
    f.reserve("kid")
    assert "$4.00 of it held by running steps" in f.refusal("kid")


def test_the_top_packet_may_go_a_little_over(tree):                 # noqa: F811
    f = funding.add(registry.get("boss"), 10)
    f.spent = 10.5
    assert f.refusal("boss") is None and f.refusal("kid")
    f.spent = 11.5
    assert "wpk fund boss" in f.refusal("boss")


def test_a_broken_file_stops_only_its_tree(tree):                   # noqa: F811
    funding.add(registry.get("boss"), 100)
    with open(os.path.join(tree, funding.FILE), "a") as fp:
        fp.write("{oops\n")
    _ready("kid", "other")
    got, why, _ = _plan()
    assert "other" in got and "cannot read" in why["kid"].text


def test_the_top_packet_is_told_once(tree):                         # noqa: F811
    funding.add(registry.get("boss"), 10)
    _step("kid", 1, 7.0)
    es = registry.entries()

    def tell(*stopped):
        projs = queue.projects(es, sconfig.load(registry.home()))
        funding.tell(funding.of_projects(projs), set(stopped), projs)
        return [n["text"] for n in notes.queued(_pkt("boss"))]
    assert len(tell()) == 1 and "Time to report" in tell()[0]
    ns = tell("kid")
    assert len(ns) == 2 and any("Work has stopped" in t and "Waiting: kid" in t for t in ns)
    assert len(tell("kid")) == 2
    funding.add(registry.get("boss"), 10)
    assert len(tell()) == 2                                         # 7 of 20: nothing to say
    n = notes.queued(_pkt("boss"))[0]
    assert notes.kind_of(n) == "sub" and n["urgent"]


def test_a_yes_funds_the_gate_and_starts_its_work(tree):            # noqa: F811
    ask = [{"id": "gate-v2", "q": "Open V2 for $30?", "recommend": "yes",
            "plan": [{"item": "3a", "to": "kid"}], "sets": {"fund_usd": 30}}]
    assert questions.validate(ask) == []
    assert questions.validate([dict(ask[0], weight="confirm")])
    assert questions.validate([dict(ask[0], sets={"fund_usd": -1})])
    out = actions.answer(_asks("boss", ask), {"gate-v2": "no"})
    assert out.code == 0 and funding.state(registry.get("boss")) is None
    out = actions.answer(_asks("boss", ask), {"gate-v2": "yes"})
    assert out.code == 0 and "$30.00 left" in out.msg
    assert funding.grants(registry.get("boss"))[0]["gate"] == "gate-v2"
    assert ("3a", "kid") in questions.approved(_pkt("boss").journal().records)
    out = actions.answer(_asks("other", ask), {"gate-v2": "yes"})
    assert out.code != 0 and "not in a managed project" in out.msg


def test_the_envelope_replaces_the_check_in_budget(tree):           # noqa: F811
    boss = registry.get("boss")
    _step("kid", 1, 60.0)
    assert "checkin_budget_usd" in checkin.over(boss)
    funding.add(boss, 10)
    assert checkin.over(boss) is None


def test_a_step_cannot_add_money(tree, monkeypatch):                # noqa: F811
    monkeypatch.setenv("WPK_STEP", "1")
    assert cli.main(["fund", "boss", "10"]) != 0
    assert funding.grants(registry.get("boss")) == []


def test_a_closed_packets_spending_still_counts(tree):              # noqa: F811
    boss = registry.get("boss")
    funding.add(boss, 100)
    _step("kid", 1, 7.0)
    decisions.sync(boss)
    registry.unregister("kid")
    assert funding.state(boss).spent == pytest.approx(7.0)


def test_what_steps_are_told(tree):                                 # noqa: F811
    os.makedirs(tree, exist_ok=True)
    with open(os.path.join(tree, "charter.md"), "w") as fp:
        fp.write("THE CHARTER " + "x" * 6000 + " END")
    with open(os.path.join(tree, "..", "..", "AGENTS.md"), "w") as fp:
        fp.write("# P\n\nIntro\n\n## Learned\n\n1. Never call it done.\n\n## Other\n\nno\n")
    funding.add(registry.get("boss"), 10)

    def told(n):
        from work_packet import prompt
        ns = executor._wider_notes(registry.get(n)["path"])
        return "".join(prompt.capped(x[1], *x[2:]) for x in ns)
    top, kid = told("boss"), told("kid")
    assert "THE CHARTER" in top and " END" in top and "$10.00 left" in top
    assert "Never call it done" in top and "Never call it done" in kid
    assert "THE CHARTER" not in kid and "Intro" not in kid
    assert "Never call it done" not in told("other")
    assert json.dumps(top)


def test_a_scheduler_pass_starts_the_rest_and_tells_the_top(tree, fakelocal):    # noqa: F811
    _step("kid", 1, 9.0)
    funding.add(registry.get("boss"), 10)
    funding.add(registry.get("boss"), 1)
    _ready("kid", "other")
    _, subs = Dispatcher(backend=fakelocal).pass_once()
    assert [x.project for x in subs] == ["other"]
    assert "Waiting: kid" in notes.queued(_pkt("boss"))[0]["text"]
