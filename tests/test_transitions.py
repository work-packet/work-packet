"""A parent hears when a person changes a sub's state (transitions.py)."""

from datetime import timedelta

import pytest

from test_checkin import LATER, _queued, _root, _set, _state, _stop, fam    # noqa: F401

from work_packet import (actions, checkin, cli, clock, closeout, executor, journal, notes, registry,
                         requests, schema, transitions, waiting)


@pytest.fixture
def pass_(monkeypatch):
    """A scheduler pass, ``after`` seconds later."""
    from work_packet import scheduler

    def go(after=transitions.SETTLE_S + 1):
        monkeypatch.setenv("WPK_NOW", schema.format_timestamp(
            clock.now() + timedelta(seconds=after)))
        scheduler._sync_requests(None)
    return go


def _mark(name, op="done", by="me", note=None):
    assert executor.mark(_root(name), op, by=by, note=note).code == 0


def test_done_starts_a_check_in(fam, pass_):                        # noqa: F811
    _stop("a", lifecycle="open")
    pass_()
    assert _state("boss") == "PAUSED"                               # b still runs: it waits
    _mark("a", note="looks good")
    pass_(5)
    assert _state("boss") == "PAUSED"                               # there may be more
    pass_()
    assert _state("boss") == "RUNNABLE"
    t = "\n".join(n["text"] for n in _queued())
    assert "The owner marked sub-packet a done. Before that, its work was finished." in t
    assert "They said: looks good" in t and "a is out" in t and "do not review it again" in t
    assert "marked one done" in _root("boss").load_memento()[1]


def test_done_wakes_a_sleeping_parent(fam, pass_):                  # noqa: F811
    _set("boss", state="SLEEPING", wake_at=LATER, waiting_on=["request:z"], wait_mode="all")
    _mark("a", "drop")
    pass_()
    assert _state("boss") == "RUNNABLE" and "It will not be finished" in _queued()[0]["text"]


def test_many_at_once_are_one_check_in(fam, pass_):                 # noqa: F811
    _mark("a")
    pass_(40)
    _mark("b")
    pass_(40)
    assert _queued() == []                                          # 40 s after the last
    pass_(30)
    assert len(_queued()) == 2 and _state("boss") == "RUNNABLE"
    pass_()
    n = [r for r in journal.read(_root("boss").journal_path).records if r["type"] == "handoff"
         and r["by"] == checkin.BY]
    assert len(n) == 1 and len(_queued()) == 2


def test_taken_back_is_no_news(fam, pass_):                         # noqa: F811
    _mark("a")
    _mark("a", "reopen")
    pass_()
    assert _queued() == [] and _state("boss") == "PAUSED"


@pytest.mark.parametrize("how", ["reopen", "new work"])
def test_opened_again_is_told_but_starts_nothing(fam, pass_, how):  # noqa: F811
    _stop("a", lifecycle="done")
    if how == "reopen":
        _mark("a", "reopen")
    else:
        assert actions.continue_(_root("a"), "More.", by="me", force=True).code == 0
    pass_()
    assert "opened sub-packet a again, which was done" in _queued()[0]["text"]
    assert _state("boss") == "PAUSED"


def test_what_the_parent_did_itself_is_no_news(fam, pass_):         # noqa: F811
    _stop("a", lifecycle="open")
    _mark("a", by="parent:boss")
    pass_()
    assert _queued() == []


def test_a_closed_and_unregistered_sub_is_still_told(fam, pass_):   # noqa: F811
    _stop("a", lifecycle="open")
    closeout.close(registry.get("a"), by="me")
    assert registry.get("a") is None
    pass_()
    assert "marked sub-packet a done" in _queued()[0]["text"] and _state("boss") == "RUNNABLE"


def test_a_parent_that_is_done_or_yours_is_left_alone(fam, pass_):  # noqa: F811
    _set("boss", state="NEEDS_INPUT", reason="?")
    _mark("a")
    pass_()
    assert _state("boss") == "NEEDS_INPUT" and len(_queued()) == 1  # it reads it later
    _set("boss", state="COMPLETED", reason=None, lifecycle="done")
    _mark("b")
    pass_()
    assert len(_queued()) == 1 and _state("boss") == "COMPLETED"


def test_work_done_by_hand_answers_the_request(fam, pass_):         # noqa: F811
    """The runner never finished it, so only the owner's word ends the parent's wait."""
    boss, a = _root("boss"), _root("a")
    requests._save({"id": "r", "title": "Do it", "state": "open", "sent": "2026-01-01T00:00:00Z",
                    "from": {"project": "boss", "wpid": boss.wpid, "path": boss.path},
                    "to": {"project": "a", "wpid": a.wpid, "path": a.path, "batch": 1}})
    _set("a", state="PAUSED", reason="claimed")
    _set("boss", state="SLEEPING", wake_at=LATER, waiting_on=["request:r"], wait_mode="all")
    pass_()
    assert not waiting.satisfied(boss, boss.load_status()[0])
    assert cli.main(["done", "a"]) == 0
    pass_()
    assert _state("boss") == "RUNNABLE"
    (n,) = _queued()
    assert notes.kind_of(n) == "result" and "marked sub-packet a done" in n["text"]
    e = requests.get(boss.wpid, "r")
    assert (e["state"], e["outcome"]) == ("delivered", "done")


def test_a_packet_without_a_parent_leaves_nothing(fam, tmp_path):   # noqa: F811
    import os
    _mark("boss")
    assert not [n for n in os.listdir(transitions._dir()) if n.startswith("moved-")]
