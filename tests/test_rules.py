"""A managed project drafts rules from the owner's answers; the owner decides (rules.py)."""

import itertools
import os
import re

import pytest

from test_checkin import _root
from test_decisions import _asks, tree       # noqa: F401 - a fixture
from test_upward import ANS, LINE, Q

from work_packet import (actions, cli, decisions, executor, funding, learn, notes, questions, registry,
                         rules, schema, trail, upward)

IDS = itertools.count(1)             # a decision is known by its packet, second and question id
A = "Never release with a check switched off."


def _boss():
    return registry.get("boss")


def _answers(*pairs, general=(), who="kid"):
    for i, (q, a) in enumerate(pairs):
        k = "q%d" % next(IDS)
        ask = [{"id": k, "q": q, "recommend": "yes"}]
        assert actions.answer(_asks(who, ask), {k: a}, by="me",
                              general=[k] if i in general else ()).code == 0


def _draft(n=1, **kw):
    d = [dict({"do": "add", "text": A, "because": ["D-001", "D-002"], "why": "it stays off"}, **kw)]
    assert rules.refusal(_boss(), d) is None
    rules.commit(_root("boss"), n, d, None)
    return rules.pending(_boss())[-1]["draft"]


@pytest.fixture
def two(tree):                                                      # noqa: F811
    _answers(("Release with lint off?", "no"), ("Release with CI off?", "no"))
    return tree


def test_what_the_top_packet_is_shown_once(two):
    s = rules.section(_boss())
    assert "**D-001** Release with lint off? Answer: no" in s and "Not what was recommended: yes" in s
    told = {t: x for t, x, *_ in funding.brief(_boss())}
    assert told["The owner's decisions, to learn from"] == s
    assert not any("learn from" in x[0] for x in funding.brief(registry.get("kid")))
    rules.commit(_root("boss"), 1, None, "2000-01-01T00:00:00Z")    # made after it was asked
    assert rules.section(_boss()) == s
    rules.commit(_root("boss"), 2, None, "9999")
    rules.commit(_root("boss"), 2, None, "9999")
    assert rules.section(_boss()) == "" and len(rules.log(_boss())) == 1
    _answers(("Three?", "yes"), general=[0])
    s = rules.section(_boss())
    assert "D-003" in s and "For the whole project" in s and "D-001" not in s


def test_many_are_shown_a_dozen_at_a_time(tree):                    # noqa: F811
    _answers(*[("Q%d?" % i, "no") for i in range(14)])
    assert len(rules.fresh(_boss())) == 12
    rules.commit(_root("boss"), 1, None, "9999")
    assert [d["id"] for d in rules.fresh(_boss())] == ["D-013", "D-014"]


def test_what_a_draft_must_rest_on(two):
    def why(**kw):
        return rules.refusal(_boss(), [dict({"do": "add", "text": A, "why": "x",
                                             "because": ["D-001", "D-002"]}, **kw)])
    assert why() is None
    assert "not a pattern" in why(because=["D-001"]) and "not a pattern" in why(because=["D-001"] * 2)
    assert "no decision D-009" in why(because=["D-009", "D-001"])
    assert "no rule R-001" in why(do="change", rule="R-001")
    _answers(("All of it?", "no"), general=[0])
    assert why(because=["D-003"]) is None
    assert "Applies to: the whole project" in open(os.path.join(two, "decisions.md")).read()
    cli.main(["decisions", "boss", "--overturn", "D-001", "-m", "yes"])
    assert "overturned" in why()
    _draft(because=["D-002", "D-003"])
    assert "already draft 1" in why(because=["D-003"])
    assert "over 4000" in rules.refusal(_boss(), [
        {"do": "add", "text": "%d " % i + "x" * 390, "why": "x", "because": ["D-003"]}
        for i in range(11)])


def test_a_parents_answers_teach_nothing(fake, tree):               # noqa: F811
    os.makedirs(tree, exist_ok=True)
    with open(os.path.join(decisions.folder(_boss()), "charter.md"), "w") as fp:
        fp.write(LINE)
    funding.add(_boss(), 10)
    p = _asks("kid", Q)
    assert upward._answer(_boss(), p, ANS).code == 0
    assert decisions.load(decisions.folder(_boss()))[0]["by"] == "parent"
    assert rules.fresh(_boss()) == []
    assert "not the owner" in rules.refusal(_boss(), [
        {"do": "add", "text": A, "why": "x", "because": ["D-001"]}])


def test_it_comes_with_the_next_questions_and_never_filled_in(two):
    n = _draft()
    assert questions.of_packet(_asks("kid", Q))[-1]["id"] == "split"        # only the top packet's
    p = _asks("boss", [{"id": "go", "q": "Next gate?", "recommend": "yes"}])
    go, r = questions.of_packet(p)
    assert (r["id"], r["rule"], r["recommend"], r["choices"]) == ("rule-1", n, None, ["yes", "no"])
    assert A in r["q"] and "D-001: Release with lint off? You answered: no" in r["context"]
    out = actions.answer(p, {}, take_recommendations=True, by="me")
    assert out.code == 0 and len(rules.pending(_boss())) == 1       # taking them all is not a yes
    assert rules.parse(rules._agents(_boss())) == []
    p = _asks("boss", [{"id": "go", "q": "Next gate?", "recommend": "yes"}])
    out = actions.answer(p, {"go": "yes", "rule-1": "yes"}, by="me")
    assert "R-001: added" in out.msg
    (rule,) = rules.parse(open(rules.path(_boss())).read())
    assert (rule["id"], rule["text"], rule["because"]) == ("R-001", A, ["D-001", "D-002"])
    assert A in "".join(x[1] for x in funding.brief(registry.get("kid")))
    assert upward._flat(A) in upward.sources(_boss())
    # it is no decision of its own, and no question of the project's
    assert not any("rule" in d["q"] for d in decisions.load(two))
    assert any(a["kind"] == "rule" for a in trail.load(two, trail.ANSWERS))


def test_a_blank_rule_is_not_an_open_question_to_the_next_step(two):
    from work_packet import prompt
    qs = [{"id": "go", "q": "Next?"}, {"id": "rule-1", "q": "Make it a rule?", "rule": 1}]
    rec = {"by": "me", "t": "t", "questions": qs, "answers": {"go": "yes"}}
    assert "rule-1" not in prompt.handoff_section([rec])
    assert "rule-1" in prompt.handoff_section([dict(rec, answers={"rule-1": "yes"})])


def test_your_own_words_or_no(two):
    _draft()
    assert rules.decide(_boss(), 1, "rule: Checks stay on.") == "R-001: added"
    assert rules.in_force(_boss()) == "- **R-001** Checks stay on. (D-001, D-002)"
    _draft(2, text="Never ship on a Friday.")
    assert "not a rule" in rules.decide(_boss(), 2, "no, too broad")
    assert rules.log(_boss())[-1]["note"] == "no, too broad" and not rules.pending(_boss())
    for t in (A, "never ship on a friday"):                 # not asked again in the same words
        assert "already draft" in rules.refusal(_boss(), [
            {"do": "add", "text": t, "because": ["D-001", "D-002"], "why": "x"}])
    with pytest.raises(ValueError):
        rules.decide(_boss(), 2, "yes")


def test_change_retire_and_what_you_wrote_yourself(two):
    p = rules.path(_boss())
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fp:
        fp.write("# Mine\n\nIntro.\n\n## Learned\n\n- By hand.\n- **R-004** Old. (D-001)\n\n## After\n\nKeep.\n")
    rules.decide(_boss(), _draft(1), "yes")
    rules.decide(_boss(), _draft(2, do="change", rule="R-004", text="New.", because=["D-002"]), "yes")
    assert open(p).read() == (
        "# Mine\n\nIntro.\n\n## Learned\n\n- By hand.\n- **R-004** New. (D-001, D-002)\n"
        "- **R-005** %s (D-001, D-002)\n\n## After\n\nKeep.\n" % A)
    rules.decide(_boss(), _draft(3, do="retire", rule="R-004", text=None, because=["D-002"]), "yes")
    assert "R-004" not in open(p).read() and "By hand." in rules.in_force(_boss())
    assert "Keep" not in rules.in_force(_boss())


def test_overturning_suspends_the_rule(two):
    rules.decide(_boss(), _draft(), "yes")
    cli.main(["decisions", "boss", "--overturn", "D-002", "-m", "yes"])
    (r,) = rules.parse(open(rules.path(_boss())).read())
    assert r["suspended"] == "suspended: D-002 was overturned" and rules.in_force(_boss()) == ""
    assert "R-001 is suspended" in rules.section(_boss())
    assert "Suspended with it: R-001" in notes.queued(_root("boss"))[-1]["text"]
    assert rules.refusal(_boss(), [{"do": "change", "rule": "R-001", "text": A, "why": "x",
                                    "because": ["D-001"]}]) is None     # the same words may return
    rules.decide(_boss(), _draft(9, do="change", rule="R-001", text="Ask first.",
                                 because=["D-001"]), "yes")
    assert rules.in_force(_boss()) == "- **R-001** Ask first. (D-001)"


def test_the_command_and_who_may(two, capsys, monkeypatch):
    _draft()
    assert cli.main(["rules", "kid"]) == 0
    assert "1. new: %s" % A in capsys.readouterr().out
    cli.main(["tree", "boss"])
    assert "1 drafted rule for you" in capsys.readouterr().out
    monkeypatch.setenv("WPK_STEP", "1")
    assert cli.main(["rules", "boss", "--adopt", "1"]) != 0 and rules.pending(_boss())
    monkeypatch.delenv("WPK_STEP")
    assert cli.main(["rules", "boss", "--adopt", "1", "-m", "Mine."]) == 0
    assert "Mine." in rules.in_force(_boss())
    assert cli.main(["rules", "other"]) != 0


def test_the_memento_is_checked(two):
    def bad(v):
        return [p for p in schema.validate_memento({"resume": "now", "rules": v}, "Go.\n")
                if p.level == "error"]
    ok = {"do": "add", "text": A, "because": ["D-001"], "why": "x"}
    assert not bad([ok]) and not bad([{"do": "retire", "rule": "R-001", "because": ["D-1"], "why": "x"}])
    for b in ([], "x", [dict(ok, do="new")], [dict(ok, text="")], [dict(ok, because="D-001")],
              [dict(ok, why=None)], [dict(ok, do="change")], [dict(ok, text="x" * 401)]):
        assert bad(b)
    assert "only the top packet" in rules.of_step(_root("kid"), [ok])
    assert "not a pattern" in rules.of_step(_root("boss"), [ok])


def test_through_a_real_step(fake, two):
    fake("drafter")
    boss = _root("boss")
    executor.admin(boss, "continue", instruction="Look.", by="me")
    out = executor.step(boss.path)
    assert out.code == 0, out.msg
    assert [x["text"] for x in rules.pending(_boss())] == [A] and rules.fresh(_boss()) == []
    assert boss.load_status()[0]["state"] == "COMPLETED"            # it did not stop for it


def test_the_inbox_no_longer_offers_rules_from_a_managed_project(two):
    assert learn.corrections() == [] or all(c["project"] == "other" for c in learn.corrections())


def test_the_board(two):
    from starlette.testclient import TestClient
    from work_packet.dash.app import create_app
    _draft()
    _asks("kid", Q)
    c = TestClient(create_app())
    t = c.get("/p/boss/tree").text
    assert A in t and "drafted, for you to decide" in t
    assert 'name="g.split"' in c.get("/p/kid").text
    csrf = re.search(r'name="csrf" value="([^"]*)"', t).group(1)
    r = c.post("/p/boss/rules", data={"csrf": csrf, "draft": "1", "op": "adopt", "was": A, "text": A},
               headers={"origin": "http://testserver"}, follow_redirects=False)
    assert r.status_code == 303 and rules.in_force(_boss()).startswith("- **R-001** " + A)
    root = _root("kid").wpid
    c.post("/p/kid/%s/act" % root, data={"csrf": csrf, "action": "answer", "a.split": "two",
                                         "g.split": "1"}, headers={"origin": "http://testserver"})
    assert decisions.load(two)[-1]["general"] is True
