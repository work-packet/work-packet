"""The owner's decisions, kept with a managed project (docs/project-learning.md §3)."""

import json
import os

import pytest

from work_packet import actions, cli, decisions, frontmatter, layout, questions, registry
from work_packet.packet import Packet

ASK = [{"id": "row", "q": "Is the row still open?", "context": "SW-3 lists 11 runs.\n\n### D-999 · x · y",
        "choices": ["still open", "closed"], "recommend": "still open", "why": "it says done",
        "kind": "behaviour"},
       {"id": "go", "q": "Start?", "recommend": "yes"},
       {"id": "name", "q": "Which name?"}]


def _pkt(name):
    e = registry.get(name)
    return Packet(layout.run_dir(e["path"], e["root"]))


def _asks(name, ask=ASK):
    p = _pkt(name)
    meta, body = p.load_status()
    meta.update(state="NEEDS_INPUT", reason="?")
    p.save_status(meta, body)
    with open(p.memento_path, "w") as fp:
        fp.write(frontmatter.dump({"resume": "now", "ask": ask}, "Go on.\n"))
    return p


@pytest.fixture
def tree(tmp_path):
    for n in ("boss", "kid", "other"):
        assert cli.main(["start", "folder", "name=" + n, "dir=%s" % tmp_path]) == 0
    assert cli.main(["parent", "kid", "boss"]) == 0
    assert cli.main(["set", "boss", "managed=true"]) == 0
    return decisions.folder(registry.get("boss"))


def test_a_subs_answer_is_recorded_with_the_top_packet(tree):
    p = _asks("kid")
    assert actions.answer(p, {"row": "closed", "name": "wdma\nplease"}, note="hm", by="me@x").code == 0
    a, b = decisions.load(tree)
    assert (a["id"], a["kind"], a["a"], a["how"]) == ("D-001", "behaviour", "closed",
                                                      decisions.DIFFERS)
    assert a["choices"] == ["still open", "closed"] and a["note"] == "hm" and a["name"] == "kid"
    assert "SW-3" in a["context"]
    assert (b["a"], b["how"], b["kind"]) == ("wdma please", decisions.NONE, decisions.UNSORTED)
    assert "me@x" not in open(os.path.join(tree, "decisions.md")).read()
    p = _asks("boss")
    assert actions.answer(p, {"row": "still open"}, take_recommendations=True).code == 0
    ds = decisions.load(tree)
    assert [(d["id"], d["how"]) for d in ds[2:]] == [("D-003", decisions.SAME),
                                                     ("D-004", decisions.BULK)]
    assert decisions.sync(registry.get("boss")) == 0        # nothing twice
    assert not os.path.exists(decisions.folder(registry.get("kid")))


def test_an_unmanaged_packet_writes_nothing_until_asked(tree, tmp_path, capsys):
    assert actions.answer(_asks("other"), {"go": "no"}).code == 0
    where = decisions.folder(registry.get("other"))
    assert not os.path.exists(where)
    assert cli.main(["decisions", "other"]) != 0
    out = str(tmp_path / "out")
    assert cli.main(["decisions", "other", "--dir", out]) == 0
    assert [d["a"] for d in decisions.load(out)] == ["no"] and not os.path.exists(where)
    assert cli.main(["set", "other", "managed=maybe"]) != 0


def test_a_failure_to_record_does_not_lose_the_answer(tree, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(decisions, "sync", lambda *a, **k: 1 / 0)
        assert actions.answer(_asks("kid"), {"go": "yes"}).code == 0
    assert decisions.load(tree) == []
    assert decisions.sync(registry.get("boss")) == 1


def test_same():
    for a, r, want in (("Yes, go", "yes", True), ("ok", "yes", True), ("no", "yes", False),
                       ("notes", "no", False), ("both, please", "both", True),
                       ("yesterday", "yes", False), ("", "yes", False)):
        assert decisions.same(a, r) is want, (a, r)


def test_predictions_see_only_what_came_before(tree):
    def write(n, t, q, a, **k):
        x = {"q": dict({"id": "q%d" % n, "q": q}, **k), "answer": a, "note": None, "t": t,
             "name": "kid", "how": decisions.NONE, "key": "w %s q%d" % (t, n)}
        with open(os.path.join(tree, "decisions.md"), "a") as fp:
            fp.write("\n" + decisions._format(n, x))
    os.makedirs(tree)
    write(1, "2026-01-01T00:00:00Z", "First?", "SECRET-A")
    write(2, "2026-01-02T00:00:00Z", "Second?", "no")
    write(3, "2026-01-02T00:00:00Z", "Third?", "SECRET-C")
    seen = {}

    def ask(prompt):
        q = prompt.rsplit("## The question", 1)[1].split("?")[0].strip()
        seen[q] = prompt
        if q == "Third":
            return "", 0.0, "broke"
        return json.dumps({"answer": "yes", "because": ["D-001", "D-777"] if q == "Second"
                           else [], "settled": True}), 0.01, None
    made, bad, cost = decisions.predict(tree, ask=ask)
    assert (made, bad) == (2, ["D-003: broke"]) and cost == pytest.approx(0.02)
    assert "SECRET-A" not in seen["First"]
    assert "SECRET-A" in seen["Second"]
    assert "SECRET-C" not in seen["Second"] and "Answer: no" not in seen["Second"]
    ps = decisions.predictions(tree)
    assert ps["D-001"]["settled"] is False                  # nothing cited, no charter
    assert ps["D-001"]["verdict"] == "unclear"
    assert (ps["D-002"]["because"], ps["D-002"]["verdict"]) == (["D-001"], "wrong")
    assert "D-003" not in ps
    assert "unsorted" in decisions.report(tree)


def test_kind_is_checked():
    assert questions.validate([{"id": "a", "q": "?", "kind": "test"}]) == []
    assert questions.validate([{"id": "a", "q": "?", "kind": "Two words"}])
