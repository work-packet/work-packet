"""What a parent decides for the owner (upward.py; docs/managed-trees.md §5)."""

import os
from datetime import timedelta

import pytest

from test_checkin import _root, _set, _stop
from test_decisions import _asks, tree       # noqa: F401 - a fixture

from work_packet import (actions, checkin, cli, clock, decisions, executor, funding, journal, notes,
                         ptree, registry, scheduler, schema, trail, upward, views)

LINE = "The planner decides how a gate is split into packets, their order and briefs."
Q = [{"id": "split", "q": "Two packets or one?", "choices": ["one", "two"], "recommend": "two"}]
OK = [{"packet": "kid", "verdict": "accept", "checked": "ran pytest: 12 passed"}]
BACK = [{"packet": "kid", "verdict": "return", "checked": "ran it: no output",
         "todo": "write the file"}]
ANS = [{"packet": "kid", "id": "split", "answer": "two", "because": LINE}]


@pytest.fixture
def gate(fake, tree):                                               # noqa: F811
    """boss heads a managed project with a charter and a funded gate; kid is its sub."""
    os.makedirs(tree, exist_ok=True)
    with open(os.path.join(tree, "charter.md"), "w") as fp:
        fp.write("# Charter\n\n**%s**\n" % LINE.replace("packets, their", "packets,\ntheir"))
    funding.add(registry.get("boss"), 100, "v1")
    checkin.sync()
    return registry.get("boss")


def _done(name="kid", **kw):
    p = _stop(name, stopped=schema.format_timestamp(clock.now()), lifecycle="open", **kw)
    return p


def _do(boss, started="9999", **d):
    up = _root(boss["name"])
    upward.queue(up, 1, dict(d, decided_at=upward.seen_at(up, d.get("review"), d.get("answer"))),
                 started)
    return upward.run()


def test_a_finished_sub_is_the_parents_first(gate):
    p = _done()
    t = upward.until(p, "COMPLETED")
    assert t > schema.format_timestamp(clock.now())
    _set("kid", with_parent=t)
    b = views.ball(p.load_status()[0])
    assert (b["who"], b["kind"]) == ("agent", "parent")
    assert views.column(p.load_status()[0]) == "Waiting"
    _set("kid", with_parent="2020-01-01T00:00:00Z")                 # it did not look in time
    assert views.ball(p.load_status()[0])["kind"] == "review"
    assert upward.until(p, "FAILED") is None and upward.until(_root("other"), "COMPLETED") is None


def test_accept(gate):
    p = _done(with_parent="2999-01-01T00:00:00Z")
    sec = upward.section(gate)
    assert "Review `kid`: kid is out" in sec and p.report_path in sec
    assert upward.refusal(gate, OK) is None
    assert _do(gate, review=OK) == [("kid", "accept: boss")]
    m = p.load_status()[0]
    assert m["lifecycle"] == "done" and "with_parent" not in m and m["seen"]
    r = [x for x in journal.read(p.journal_path).records if x.get("op") == "done"][0]
    assert r["by"] == "parent:boss" and "12 passed" in r["note"] and trail.who(r["by"]) == "packet"
    assert upward.section(gate) == "" and upward.run() == []
    decisions.sync(gate)
    row = next(r for r in ptree.rows(decisions.folder(gate)) if r["name"] == "kid")
    assert (row["state"], row["checked"]) == ("accepted", "ran pytest: 12 passed")
    assert "parents accepted 1 and returned 0" in trail.report(decisions.folder(gate), "boss") or \
        not trail.load(decisions.folder(gate), trail.STEPS)
    assert executor.mark(p, "reopen", by="me@x").code == 0          # you can always take it back


def test_return_and_then_it_is_yours(gate):
    for i in range(upward.MAX_RETURNS):
        p = _done()
        assert upward.refusal(gate, BACK) is None
        assert _do(gate, review=BACK) == [("kid", "return: boss")]
        assert p.load_status()[0]["state"] == "RUNNABLE"
        text = p.load_memento()[1]
        assert "write the file" in text and "no new permission" in text
    p = _done()
    assert "ask the owner" in upward.refusal(gate, BACK)
    assert upward.until(p, "COMPLETED") is None
    assert actions.continue_(p, "Again.", by="me@x", force=True).code == 0
    _done()
    assert upward.refusal(gate, BACK) is None                       # you acted: it starts over


def test_an_answer_must_rest_on_the_charter(gate):
    p = _asks("kid", Q)
    assert upward.until(p, "NEEDS_INPUT")
    assert "`split`: Two packets or one?" in upward.section(gate)
    bad = "It recommends two, and that seems right to me."
    assert "word for word" in upward.refusal(gate, answer=[dict(ANS[0], because=bad)])
    assert "word for word" in upward.refusal(gate, answer=[dict(ANS[0], because="gate")])
    assert "choices" in upward.refusal(gate, answer=[dict(ANS[0], answer="three")])
    assert _do(gate, answer=ANS) == [("kid", "answered: boss")]
    assert p.load_status()[0]["state"] == "RUNNABLE"
    (d,) = decisions.load(decisions.folder(gate))
    assert (d["a"], d["by"]) == ("two", "parent") and LINE in d["note"]
    assert "1 answered by a parent packet, 0 of them" in decisions.report(decisions.folder(gate))
    a = trail.load(decisions.folder(gate), trail.ANSWERS)[0]
    assert (a["by"], a["via"]) == ("packet", "parent")


@pytest.mark.parametrize("more", [{"grants": ["Bash(git push:*)"]}, {"sets": {"fund_usd": 5}},
                                  {"plan": [{"item": "1", "to": "x"}]}, {"request": "x"}])
def test_what_stays_the_owners(gate, more):
    p = _asks("kid", [dict(Q[0], **more)])
    assert upward.until(p, "NEEDS_INPUT") is None and upward.section(gate) == ""
    assert "owner's to answer" in upward.refusal(gate, answer=ANS)
    assert _do(gate, answer=ANS) == []
    assert "was not carried out" in notes.queued(_root("boss"))[-1]["text"]
    assert p.load_status()[0]["state"] == "NEEDS_INPUT"


def test_all_of_a_packets_questions_or_none(gate):
    _asks("kid", Q + [{"id": "name", "q": "Which name?"}])
    assert "also asks name" in upward.refusal(gate, answer=ANS)


def test_only_its_own_subs_and_only_in_an_open_gate(gate, tmp_path):
    _done("other")
    assert "not a sub-packet" in upward.refusal(gate, [dict(OK[0], packet="other")])
    assert "only the owner" in upward.refusal(registry.get("other"), OK)
    _done()
    _set("kid", stopped="2020-01-01T00:00:00Z")
    assert "before the first gate" in upward.refusal(gate, OK) and upward.section(gate) == ""
    _done()
    assert ptree.hold(gate, "me").code == 0
    assert "on hold" in upward.refusal(registry.get("boss"), OK)


def test_you_acted_first(gate):
    p = _done()
    up = _root("boss")
    at = upward.seen_at(up, OK)
    _set("kid", updated="2028-01-01T00:00:00Z")
    upward.queue(up, 1, {"review": OK, "decided_at": at}, "9999")
    assert upward.run() == [] and p.load_status()[0].get("lifecycle") == "open"
    assert "moved on" in notes.queued(up)[-1]["text"]


def test_a_busy_sub_is_tried_again(gate, monkeypatch):
    _done()
    with monkeypatch.context() as m:
        m.setattr(executor, "mark", lambda *a, **k: executor.Outcome(executor.LEASED, "busy"))
        assert _do(gate, review=OK) == []
    assert upward.run() == [("kid", "accept: boss")]


def test_a_question_it_leaves_goes_to_you(gate):
    p = _asks("kid", Q)
    _set("kid", with_parent="2999-01-01T00:00:00Z", updated="2026-01-01T00:00:00Z")
    _do(gate, started="2025-01-01T00:00:00Z")                       # asked after the step began
    assert "with_parent" in p.load_status()[0]
    _do(gate, started="2026-01-02T00:00:00Z")
    assert views.ball(p.load_status()[0])["kind"] == "question"


def test_the_memento_is_checked():
    def bad(**m):
        return [x for x in schema.validate_memento(dict({"resume": "now"}, **m), "Go.\n")
                if x.level == "error"]
    assert not bad(review=OK + [dict(BACK[0], packet="b")], answer=ANS)
    assert bad(review=[]) and bad(review=[dict(OK[0], verdict="maybe")])
    assert bad(review=[dict(BACK[0], todo="")]) and bad(review=OK + OK)
    assert bad(answer=[{"packet": "kid", "id": "x", "answer": "y"}])


def test_overturning_tells_those_it_touched(gate, capsys):
    _asks("kid", Q)
    _do(gate, answer=ANS)
    assert cli.main(["decisions", "kid", "--overturn", "d-001", "-m", "one"]) == 0
    old, new = decisions.load(decisions.folder(gate))
    assert (new["overturns"], new["a"], new["by"]) == ("D-001", "one", "owner")
    for n in ("kid", "boss"):
        t = notes.queued(_root(n))[-1]["text"]
        assert "changed D-001" in t and LINE in t
    assert "1 of them overturned" in decisions.report(decisions.folder(gate))
    assert cli.main(["decisions", "kid", "--overturn", "D-001", "-m", "two"]) != 0
    assert decisions.sync(gate) == 0


def test_through_real_steps(gate, fake, monkeypatch):
    """The sub asks; its parent answers from the charter; it finishes; its parent accepts.
    The owner is never asked."""
    fake("reviewer")
    kid, boss = _root("kid"), _root("boss")
    executor.admin(kid, "continue", instruction="Do it.", by="me")
    assert executor.step(kid.path).code == 0
    assert views.ball(kid.load_status()[0])["kind"] == "parent"
    scheduler._sync_requests(None)                          # the check-in starts the parent
    assert boss.load_status()[0]["state"] == "RUNNABLE"
    monkeypatch.setenv("WPK_FAKE_BECAUSE", "It recommends two, so two it is.")
    out = executor.step(boss.path)
    assert out.code == executor.FAILED and "word for word" in out.msg
    monkeypatch.delenv("WPK_FAKE_BECAUSE")
    assert executor.step(boss.path).code == 0
    scheduler._sync_requests(None)
    assert kid.load_status()[0]["state"] == "RUNNABLE"
    monkeypatch.setenv("WPK_NOW", schema.format_timestamp(clock.now() + timedelta(minutes=5)))
    assert executor.step(kid.path).code == 0
    assert views.ball(kid.load_status()[0])["kind"] == "parent"
    scheduler._sync_requests(None)
    assert boss.load_status()[0]["state"] == "RUNNABLE"
    assert executor.step(boss.path).code == 0
    scheduler._sync_requests(None)
    assert kid.load_status()[0]["lifecycle"] == "done"
    assert [d["by"] for d in decisions.load(decisions.folder(gate))] == ["parent"]


def test_a_step_that_asks_for_money_asks_you_at_once(gate, fake, monkeypatch):
    fake("reviewer")
    monkeypatch.setenv("WPK_FAKE_MORE", '{"sets": {"fund_usd": 5}}')
    kid = _root("kid")
    executor.admin(kid, "continue", instruction="Do it.", by="me")
    assert executor.step(kid.path).code == 0
    assert views.ball(kid.load_status()[0])["kind"] == "question"


def test_a_returned_request_is_waited_for_again(gate, monkeypatch):
    """The planner returns the work and waits for it: it must sleep until it is back."""
    from work_packet import requests, waiting
    boss, kid = _root("boss"), _root("kid")
    requests._save({"id": "r", "title": "Do it", "state": "open", "sent": "2026-01-01T00:00:00Z",
                    "from": {"project": "boss", "wpid": boss.wpid, "path": boss.path},
                    "to": {"project": "kid", "wpid": kid.wpid, "path": kid.path, "batch": 1}})

    def later():
        monkeypatch.setenv("WPK_NOW", schema.format_timestamp(clock.now() + timedelta(minutes=5)))
    _done()
    scheduler._sync_requests(None)
    assert requests.get(boss.wpid, "r")["state"] == "delivered" and len(notes.queued(boss)) == 1
    _set("boss", state="SLEEPING", reason=None, wake_at="2999-01-01T00:00:00Z", waiting_on=["request:r"],
         wait_mode="all")
    assert waiting.wake_due(boss, boss.load_status()[0])            # what went wrong: due at once
    _do(gate, review=BACK)
    assert not waiting.wake_due(boss, boss.load_status()[0])
    later()
    scheduler._sync_requests(None)
    assert boss.load_status()[0]["state"] == "SLEEPING"
    _done()
    later()
    scheduler._sync_requests(None)
    assert boss.load_status()[0]["state"] == "RUNNABLE"
    assert len(notes.queued(boss)) == 2                             # once, not twice
    assert requests.get(boss.wpid, "r")["state"] == "delivered"
