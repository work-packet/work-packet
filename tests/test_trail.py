"""How a managed project ran, kept with it (docs/project-learning.md §3a)."""

import json
import os
import shutil

from test_decisions import _asks, _pkt, tree       # noqa: F401 - a fixture

from work_packet import actions, checkin, cli, closeout, decisions, journal, layout, registry, trail


def _step(name, n, cost, **k):
    d = os.path.join(_pkt(name).path, "steps", "%04d" % n)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "meta.json"), "w") as fp:
        json.dump(dict({"step": n, "attempt": 1, "start": "2026-01-01T00:00:00Z",
                        "end": "2026-01-01T00:10:00Z", "cost_usd": cost,
                        "tokens": {"output_tokens": 5}}, **k), fp)


def test_raw_facts_are_kept_once(tree):                             # noqa: F811
    _step("boss", 1, 1.0)
    _step("kid", 1, 3.0)
    _step("kid", 2, 9.0, end=None)                                  # still running
    p = _asks("kid")
    journal.append(p.journal_path, {"type": "commit-begin", "t": "2026-01-01T00:10:00Z",
                                    "step": 1, "decision": {"state": "NEEDS_INPUT",
                                                            "reason": "?", "summary": "long"}})
    assert actions.answer(p, {"row": "still open"}, by="me@x", via="board",
                          preset=["row"]).code == 0
    steps, events, asks = (trail.load(tree, f) for f in (trail.STEPS, trail.EVENTS, trail.ANSWERS))
    assert [(s["packet"], s["cost_usd"]) for s in steps] == [("boss", 1.0), ("kid", 3.0)]
    row, go, name = asks
    assert (row["via"], row["preset"], row["how"], row["asked"]) == (
        "board", True, decisions.SAME, "2026-01-01T00:10:00Z")
    assert (go["answer"], go["how"], go["preset"], go["together"]) == (None, "left blank", False, 3)
    stop = next(e for e in events if e["type"] == "commit-begin")
    assert stop["state"] == "NEEDS_INPUT" and "summary" not in stop
    assert "me@x" not in "".join(open(os.path.join(tree, "data", f)).read()
                                 for f in os.listdir(os.path.join(tree, "data")))
    assert [w[:2] for w in trail.waits(events)] == [("kid", "NEEDS_INPUT")]
    assert trail.waits([e for e in events if e["type"] != "handoff"]) == [
        ("kid", "NEEDS_INPUT", None)]
    n = len(steps) + len(events) + len(asks)
    decisions.sync(registry.get("boss"))
    assert sum(len(trail.load(tree, f)) for f in (trail.STEPS, trail.EVENTS, trail.ANSWERS)) == n
    text = trail.report(tree, "boss")
    assert "$4.00" in text and "boss: 25%" in text and "2 left blank" in text


def test_a_torn_line_is_filled_in_again(tree):                      # noqa: F811
    _step("kid", 1, 3.0)
    decisions.sync(registry.get("boss"))
    p = os.path.join(tree, "data", trail.STEPS)
    text = open(p).read()
    open(p, "w").write(text[:len(text) // 2])
    decisions.sync(registry.get("boss"))
    assert [s["cost_usd"] for s in trail.load(tree, trail.STEPS)] == [3.0]


def test_versions_of_the_charter_and_rules(tree):                   # noqa: F811
    boss = registry.get("boss")
    decisions.sync(boss)
    for text in ("one", "one", "two"):
        with open(os.path.join(tree, "charter.md"), "w") as fp:
            fp.write(text)
        decisions.sync(boss)
    with open(os.path.join(tree, "..", "..", "AGENTS.md"), "w") as fp:
        fp.write("rules")
    decisions.sync(boss)
    assert [(e["file"], e["text"]) for e in trail.load(tree, trail.EVENTS)
            if e["type"] == "file"] == [("charter.md", "one"), ("charter.md", "two"),
                                        ("AGENTS.md", "rules")]


def test_a_stop_and_a_close_are_kept(tree):                         # noqa: F811
    checkin.sync()
    checkin.sync()
    _step("kid", 1, 3.0)
    p = _pkt("kid")
    meta, body = p.load_status()
    meta.update(state="COMPLETED", updated="2026-02-01T00:00:00Z")
    p.save_status(meta, body)
    checkin.sync()
    assert len(trail.load(tree, trail.STEPS)) == 1
    _step("kid", 2, 4.0)
    kid = registry.get("kid")
    closeout.close(kid, by="me", force=True)
    shutil.rmtree(layout.packet_folder(kid["path"]))
    assert len(trail.load(tree, trail.STEPS)) == 2
    decisions.sync(registry.get("boss"))
    assert len(trail.load(tree, trail.STEPS)) == 2                  # it outlives the packet


def test_a_folder_of_its_own(tree, tmp_path):                       # noqa: F811
    home = str(tmp_path / "home")
    assert cli.main(["set", "boss", "managed=" + home]) == 0
    assert actions.answer(_asks("kid"), {"go": "no"}).code == 0
    assert [d["a"] for d in decisions.load(os.path.join(home, "docs", "dev"))] == ["no"]
    assert not os.path.exists(tree)
    assert cli.main(["set", "boss", "managed=some/where"]) != 0
