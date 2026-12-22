"""A project's packets as one tree; hold, freeze, thaw (ptree.py)."""

import os
import shutil

from test_checkin import _root, _set, _stop
from test_decisions import _asks, tree       # noqa: F401 - a fixture
from test_funding import _plan, _ready
from test_trail import _step

from work_packet import (actions, checkin, cli, clock, decisions, executor, funding,
                         notes, ptree, registry, schema)


def _boss():
    return registry.get("boss")


def test_a_packet_stays_in_the_tree_when_it_is_gone(tree, tmp_path, capsys):   # noqa: F811
    ask = [{"id": "g", "q": "Go?", "recommend": "yes", "plan": [{"item": "2a", "to": "kid"}]}]
    assert actions.answer(_asks("boss", ask), {"g": "yes"}).code == 0
    assert cli.main(["start", "folder", "name=grandkid", "dir=%s" % tmp_path]) == 0
    assert cli.main(["parent", "grandkid", "kid"]) == 0
    _step("kid", 1, 3.0)
    _step("grandkid", 1, 2.0)
    _stop("kid", lifecycle="open")
    decisions.sync(_boss())
    r = {x["name"]: x for x in ptree.rows(tree)}
    assert (r["kid"]["item"], r["kid"]["because"], r["kid"]["outcome"]) == (
        "2a", ["D-001"], "kid is out")
    assert r["kid"]["parent"] == _boss()["root"] and "parent" not in r["boss"]
    path = registry.get("kid")["path"]
    registry.unregister("kid")
    shutil.rmtree(path)
    v = ptree.view(_boss())
    assert [(x["name"], x["depth"], x["live"]) for x in v["rows"]] == [
        ("boss", 0, True), ("kid", 1, False), ("grandkid", 2, True)]
    assert v["rows"][1]["state"] == "closed" and v["rows"][1]["total"] == 5.0 and v["usd"] == 5.0
    # what is under the closed one is still the project's: its decisions, its money
    assert decisions.head(registry.get("grandkid"))["name"] == "boss"
    funding.add(_boss(), 1)
    _ready("grandkid")
    assert _plan()[1]["grandkid"].code == "fund"
    capsys.readouterr()
    assert cli.main(["tree", "grandkid"]) == 0
    out = capsys.readouterr().out
    assert "    grandkid" in out and "[item 2a D-001] kid is out" in out
    assert cli.main(["tree", "boss", "--json"]) == 0


def test_a_packet_moved_out_is_forgotten(tree):                     # noqa: F811
    decisions.sync(_boss())
    assert len(ptree.rows(tree)) == 2
    assert cli.main(["parent", "kid", "--none"]) == 0
    decisions.sync(_boss())
    assert [r["name"] for r in ptree.rows(tree)] == ["boss"]


def test_an_unmanaged_tree_is_shown_and_nothing_written(tree, capsys):      # noqa: F811
    assert cli.main(["parent", "kid", "other"]) == 0
    assert cli.main(["tree", "kid"]) == 0
    assert "other: 2 packets" in capsys.readouterr().out
    assert not os.path.exists(decisions.folder(registry.get("other")))


def test_hold_and_release(tree):                                    # noqa: F811
    _ready("boss", "kid", "other")
    assert {"boss", "kid", "other"} <= _plan()[0] | {k for k, r in _plan()[1].items()
                                                     if r.code != "hold"}
    assert cli.main(["tree", "boss", "--hold", "-m", "later"]) == 0
    got, why, _ = _plan()
    assert why["boss"].code == why["kid"].code == "hold" and "later" in why["kid"].text
    assert "other" in got and "other" not in ptree.of_projects(_plan()[2].projs)
    assert _root("kid").load_status()[0]["state"] == "RUNNABLE"
    assert ptree.hold(registry.get("kid"), "me").code != 0
    assert cli.main(["tree", "boss", "--release"]) == 0
    assert not any(r.code == "hold" for r in _plan()[1].values())


def test_a_held_parent_is_not_started_by_a_check_in(tree):          # noqa: F811
    checkin.sync()
    ptree.hold(_boss(), "me")
    _stop("kid", state="FAILED", reason="x", lifecycle="open")
    assert checkin.sync() == [("kid", "reported to boss")]
    assert _root("boss").load_status()[0]["state"] != "RUNNABLE"
    ptree.release(_boss(), "me")
    assert [n for n, _ in checkin.sync()] == ["boss"]


def test_freeze_refuses_what_could_be_lost(tree, monkeypatch):      # noqa: F811
    monkeypatch.setattr(ptree, "_unsaved", lambda fam, h: ["kid: 3 files not committed"])
    res = ptree.freeze(_boss(), "me")
    assert res.code != 0 and "3 files" in res.msg
    assert "tree" not in _boss() and "frozen" not in registry.get("kid")
    assert ptree.freeze(_boss(), "me", force=True).code == 0
    assert "3 files not committed" in open(os.path.join(tree, ptree.FROZEN)).read()


def test_freeze_and_thaw(tree, monkeypatch, capsys):                # noqa: F811
    from work_packet.dash import data
    monkeypatch.setattr(ptree, "_unsaved", lambda fam, h: [])
    _asks("kid", [{"id": "n", "q": "Which name?", "recommend": "wdma"}])
    _set("boss", state="COMPLETED", reason=None, lifecycle="open",
         stopped=schema.format_timestamp(clock.now()))
    kid_files = sorted(os.listdir(registry.get("kid")["path"]))
    assert cli.main(["tree", "boss", "--freeze", "-m", "until spring"]) == 0
    page = open(os.path.join(tree, ptree.FROZEN)).read()
    assert "until spring" in page and "kid `n`: Which name? (it recommends: wdma)" in page
    assert sorted(os.listdir(registry.get("kid")["path"])) == kid_files
    names = {c["name"] for v in data.board()[0].values() for c in v}
    assert "other" in names and not {"boss", "kid"} & names
    capsys.readouterr()
    cli.main(["ps"])
    assert "kid" not in capsys.readouterr().out
    assert ptree.release(_boss(), "me").code != 0
    _ready("kid")
    assert _plan()[1]["kid"].code == "hold"

    assert cli.main(["tree", "boss", "--thaw"]) == 0
    assert "frozen" not in registry.get("kid") and _boss()["tree"] == "thaw"
    boss = _root("boss")
    assert boss.load_status()[0]["state"] == "RUNNABLE"
    assert "Do not carry on where it left off" in boss.load_memento()[1]
    got, why, _ = _plan()
    assert why["kid"].code == "hold" and why.get("boss", why["kid"]).code != "hold" or "boss" in got
    # the yes that funds the next gate sets the rest going
    ask = [{"id": "g", "q": "Next?", "recommend": "yes", "sets": {"fund_usd": 50}}]
    assert actions.answer(_asks("boss", ask), {"g": "yes"}).code == 0
    assert "tree" not in _boss()


def test_not_while_a_step_runs(tree, monkeypatch):                  # noqa: F811
    from work_packet import lease
    p = _root("kid")
    lz = lease.Lease(p.lease_path, 1, 1, 60).acquire()
    try:
        res = ptree.freeze(_boss(), "me")
    finally:
        lz.release()
    assert res.code != 0 and "running in kid" in res.msg and "tree" not in _boss()


def test_a_step_may_not(tree, monkeypatch):                         # noqa: F811
    monkeypatch.setenv("WPK_STEP", "1")
    assert cli.main(["tree", "boss", "--hold"]) != 0 and "tree" not in _boss()


def test_the_boards_page(tree):                                     # noqa: F811
    from starlette.testclient import TestClient
    from work_packet.dash.app import create_app
    decisions.sync(_boss())
    c = TestClient(create_app())
    r = c.get("/p/kid/tree")
    assert r.status_code == 200 and "/p/boss" in r.text and "2 packets" in r.text
    assert "/p/kid/tree" in c.get("/p/kid").text and "/p/other/tree" not in c.get("/p/other").text
