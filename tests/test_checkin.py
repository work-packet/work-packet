"""Check-ins: a parent hears of its sub-packets (docs/sub-packets.md §3)."""

import json
import os

import pytest

from conftest import make_project
from work_packet import (actions, checkin, cli, clock, executor, frontmatter, journal, layout,
                         limits, lineage, notes, presence, project, prompt, questions, registry,
                         requests, scheduler)
from work_packet.packet import Packet

LATER = "2026-12-31T00:00:00Z"
REPORT = "## Outcome\nx\n## Decisions\nnone\n## Deliverables\nnone\n## Open items\n%s\n"


def _root(name):
    e = registry.get(name)
    return Packet(layout.run_dir(e["path"], e["root"]))


def _set(name, **kw):
    pkt = _root(name)
    meta, body = pkt.load_status()
    meta.update(kw)
    pkt.save_status(meta, body)
    return pkt


_n = [0]


def _stop(name, state="COMPLETED", left="none", **kw):
    """The sub's step ended: a new ``updated``, as a commit writes."""
    _n[0] += 1
    pkt = _set(name, state=state, step=_n[0], updated="2027-01-01T00:%02d:%02dZ" % divmod(
        _n[0], 60), **kw)
    if state in ("COMPLETED", "FAILED"):
        with open(pkt.report_path, "w") as fp:
            fp.write(frontmatter.dump({"outcome": "%s is out" % name, "deliverables": [
                {"path": "state/x.md", "what": "x"}]}, REPORT % left))
    return pkt


def _state(name):
    return _root(name).load_status()[0]["state"]


@pytest.fixture
def fam(tmp_path, fake):
    """``boss``, never handed to the runner, with running subs ``a`` and ``b``."""
    project.new("boss", None, path=str(tmp_path / "boss"))
    boss = registry.get("boss")
    for n in ("a", "b"):
        project.new(n, "Do it.\n", path=str(tmp_path / n),
                    extra={"origin": {"by": "user", "parent": boss["root"]}})
    assert checkin.sync() == []
    assert _root("boss").load_status()[0]["reason"] == "setup"
    return boss


def _queued(name="boss"):
    return notes.queued(_root(name))


def test_one_check_in_once_all_are_back(fam):
    _stop("a", left="- npm cannot open it")
    assert checkin.sync() == [("a", "reported to boss")]
    (n,) = _queued()
    assert n["kind"] == "sub" and n["src"] == "a" and "urgent" not in n
    assert "a is out" in n["text"] and "npm cannot open it" in n["text"]
    assert _state("boss") == "PAUSED"                      # b still runs
    assert checkin.sync() == []
    _stop("b")
    assert dict(checkin.sync())["boss"] == "check-in step: a, b"
    boss = _root("boss")
    assert _state("boss") == "RUNNABLE"
    assert boss.load_memento()[1].startswith("This is a check-in.")
    assert checkin.sync() == [] and len(_queued()) == 2     # the step takes them
    r = [x for x in journal.read(boss.journal_path).records if x["type"] == "handoff"][-1]
    assert r["by"] == checkin.BY and r["defer"] is True
    text = prompt.handoff_section([r]) + notes.section(_queued())
    assert "not by the owner" in text and "New work" not in text
    assert "report from sub-packet a" in text and "Notes from the owner" not in text


def test_the_step_takes_the_notes_and_a_later_stop_is_news(fam, fake):
    _stop("a")
    _stop("b")
    checkin.sync()
    assert executor.step(_root("boss").path).code == 0
    assert _queued() == []
    _set("boss", state="COMPLETED")
    assert checkin.sync() == []
    executor.admin(_root("a"), "continue", instruction="More.", by="me")
    assert checkin.sync() == []
    _stop("a")
    assert dict(checkin.sync())["boss"] == "check-in step: a"


@pytest.mark.parametrize("state,kw,say", [
    ("FAILED", {"reason": "no compiler"}, "no compiler"),
    ("NEEDS_INPUT", {"reason": "Which branch?"}, "Which branch?"),
    ("PAUSED", {"reason": "day budget", "stopped": LATER}, "stopped by a limit: day budget")])
def test_trouble_is_told_at_once(fam, state, kw, say):
    _stop("a", state, **kw)
    assert dict(checkin.sync())["boss"] == "check-in step: a"
    assert say in _queued()[0]["text"]


def test_a_sub_you_paused_or_closed_is_not_news(fam):
    _stop("a", "PAUSED", reason="by hand")
    _stop("b", lifecycle="done")
    assert checkin.sync() == [] and _queued() == []


@pytest.mark.parametrize("kw", [
    {"state": "PAUSED", "reason": "by hand"}, {"state": "PAUSED", "reason": "claimed"},
    {"state": "NEEDS_INPUT", "reason": "?"}, {"state": "FAILED", "reason": "x"},
    {"state": "COMPLETED", "taken_by": "me"}])
def test_a_parent_you_hold_only_gets_the_note(fam, kw):
    _set("boss", **kw)
    _stop("a", "FAILED", reason="x")
    assert checkin.sync() == [("a", "reported to boss")]
    assert _state("boss") == kw["state"] and len(_queued()) == 1


def test_a_closed_parent_gets_nothing(fam):
    _set("boss", state="COMPLETED", lifecycle="done")
    _stop("a", "FAILED", reason="x")
    assert checkin.sync() == [] and _queued() == []


def test_a_sleeping_parent_wakes_for_trouble_not_for_each_result(fam):
    _set("boss", state="SLEEPING", wake_at=LATER, waiting_on=["request:z"], wait_mode="all")
    _stop("a")
    checkin.sync()
    assert _state("boss") == "SLEEPING"
    _stop("b", "NEEDS_INPUT", reason="Which?")
    assert dict(checkin.sync())["boss"] == "woken: a, b"
    assert _state("boss") == "RUNNABLE"


def test_a_usage_limit_is_not_lifted_by_a_check_in(fam):
    _set("boss", state="SLEEPING", wake_at=LATER, reason="usage limit; resumes 12:00 UTC")
    _stop("a", "FAILED", reason="x")
    checkin.sync()
    assert _state("boss") == "SLEEPING"
    pkt = _root("boss")
    executor.admin(pkt, "wake", by=checkin.BY)
    assert not executor._acted_since(pkt, None)
    _set("boss", state="SLEEPING", wake_at=LATER)
    executor.admin(pkt, "wake", by="me")
    assert executor._acted_since(pkt, None)


def test_your_session_shows_it_instead(fam, monkeypatch):
    here = [True]
    monkeypatch.setattr(presence, "attended", lambda *a, **k: (here[0], 1))
    _stop("a", "FAILED", reason="x")
    checkin.sync()
    assert _state("boss") == "PAUSED"
    from work_packet import briefing
    got = briefing.new_notes(fam["path"], fam["root"], "s1")
    assert "a report from sub-packet a, not from the owner" in got
    here[0] = False
    assert checkin.sync() == [] and _state("boss") == "PAUSED"      # you were told
    _stop("b", "FAILED", reason="y")
    assert dict(checkin.sync())["boss"] == "check-in step: b"


def test_note_mode_asks_first(fam):
    project.set_values(fam["path"], [("checkin", "note")], "me")
    _stop("a", "FAILED", reason="x")
    assert dict(checkin.sync())["boss"] == "asks you first: a"
    boss = _root("boss")
    (q,) = questions.of_packet(boss)
    assert q["id"] == "checkin" and "note" in q["context"]
    assert checkin.sync() == []
    assert actions.answer(boss, take_recommendations=True, by="me").code == 0
    assert _state("boss") == "RUNNABLE"


def test_it_asks_after_too_many_or_too_much(fam, monkeypatch):
    lim = dict(lineage.limits(), max_checkins=1)
    monkeypatch.setattr(lineage, "limits", lambda h=None: lim)
    _stop("a", "FAILED", reason="x")
    assert dict(checkin.sync())["boss"].startswith("check-in step")
    executor.step(_root("boss").path)
    _set("boss", state="COMPLETED")
    _stop("b", "FAILED", reason="x")
    assert dict(checkin.sync())["boss"] == "asks you first: b"
    assert "1 times" in questions.of_packet(_root("boss"))[0]["context"]
    actions.answer(_root("boss"), take_recommendations=True, by="me")
    assert checkin.over(fam) is None                       # you acted: it counts from here
    lim.update(checkin_budget_usd=0.01)
    clock_now = "2099-01-01T00:00:00Z"
    sd = _root("a").step_dir(1)
    os.makedirs(sd)
    with open(os.path.join(sd, "meta.json"), "w") as fp:
        json.dump({"cost_usd": 3.0, "end": clock_now}, fp)
    assert "$3.00" in checkin.over(fam)
    lim.update(checkin_budget_usd=0)
    assert checkin.over(fam) is None


def test_what_stopped_before_is_not_news(tmp_path, fake):
    project.new("boss", None, path=str(tmp_path / "boss"))
    boss = registry.get("boss")
    project.new("a", "Do it.\n", path=str(tmp_path / "a"),
                extra={"origin": {"by": "user", "parent": boss["root"]}})
    project.new("late", "Do it.\n", path=str(tmp_path / "late"))
    _stop("a")
    assert checkin.sync() == [] and checkin.sync() == []    # stopped before the feature
    _stop("late")
    lineage.set_parent(registry.get("late"), boss, "me")
    assert checkin.sync() == [] and _queued() == []


def test_a_crash_while_reporting_leaves_one_note(fam, monkeypatch):
    real = checkin._save
    calls = []

    def save(w, rec, h=None):
        calls.append(rec)
        if len(calls) == 2:
            raise OSError("gone")
        real(w, rec, h)
    monkeypatch.setattr(checkin, "_save", save)
    _stop("a")
    checkin.sync()
    assert len(_queued()) == 1
    checkin.sync()
    assert len(_queued()) == 1


# --- requests ---------------------------------------------------------------------------------

def _brief(state_dir, rid, to, item=None, repo=None):
    os.makedirs(os.path.join(state_dir, "requests"), exist_ok=True)
    m = {"title": "Do %s" % rid, "to": to}
    if item:
        m["item"] = item
    if repo:
        m["repo"] = [{"name": "r", "from": repo}]
    with open(requests.brief_path(state_dir, rid), "w") as fp:
        fp.write(frontmatter.dump(m, "## Task\nIt.\n"))


def test_a_requests_result_is_the_note_and_starts_a_stopped_requester(fam):
    boss = _root("boss")
    _brief(boss.state_dir, "r", "worker")
    requests.send(boss, "r", by="me")
    _stop("a", "PAUSED", reason="by hand")
    _stop("b", "PAUSED", reason="by hand")
    _set("boss", state="COMPLETED")
    _stop("worker")
    scheduler._sync_requests(None)
    (n,) = _queued()
    assert n["kind"] == "result"                            # one note, not two
    assert _state("boss") == "RUNNABLE"
    executor.step(boss.path)
    _set("boss", state="COMPLETED")
    executor.admin(_root("worker"), "resume", by="me")
    executor.admin(_root("worker"), "continue", instruction="More.", by="me")
    _stop("worker", "FAILED", reason="x")
    scheduler._sync_requests(None)
    (n,) = _queued()
    assert n["kind"] == "sub" and _state("boss") == "RUNNABLE"


def _approve(pkt, plan, answer="yes"):
    journal.append(pkt.journal_path, {
        "type": "handoff", "t": "2026-10-01T00:00:00Z", "by": "me", "from": "NEEDS_INPUT",
        "to": "RUNNABLE", "answers": {"p": answer}, "questions": questions.normalise(
            [{"id": "p", "q": "Go?", "plan": plan}])})


def test_a_plan_question(fam):
    ok = [{"item": "2a", "to": "w", "repo": ["https://x/y"]}]
    assert questions.validate([{"id": "p", "q": "Go?", "plan": ok}]) == []
    for bad in ([], [{"to": "w"}], [{"item": "2a", "to": "Bad W"}], [{"item": 1, "to": "w",
                "repo": "x"}], [{"item": 1, "to": "w", "url": "x"}]):
        assert questions.validate([{"id": "p", "q": "Go?", "plan": bad}])
    assert questions.validate([{"id": "p", "q": "Go?", "plan": ok, "choices": ["a", "b"]}])
    (q,) = questions.normalise([{"id": "p", "q": "Go?", "plan": ok}])
    assert "2a in w (from https://x/y)" in "\n".join(questions.as_text(q))


def test_only_what_the_owner_approved_may_be_sent(fam, monkeypatch):
    boss = _root("boss")
    st = boss.state_dir
    _brief(st, "r", "w", item="2a", repo="https://x/y")

    def why(rid="r"):
        return requests.may_send(boss, [rid], st)
    assert "not approved item 2a" in why()
    _approve(boss, [{"item": "2a", "to": "w"}])
    assert "does not name the repo https://x/y" in why()
    _approve(boss, [{"item": "2a", "to": "w", "repo": ["https://x/y"]}])
    assert why() is None
    _brief(st, "other", "elsewhere", item="2a")
    assert "for packet elsewhere" in why("other")
    _brief(st, "bare", "w")
    assert "no `item:`" in why("bare")
    monkeypatch.setattr(checkin, "over", lambda *a, **k: "too much")
    assert "too much" in why()
    monkeypatch.undo()


def test_a_no_takes_the_approval_back(fam):
    boss = _root("boss")
    _approve(boss, [{"item": "2a", "to": "w"}])
    _approve(boss, [{"item": "2a", "to": "w"}], answer="no")
    assert questions.approved(journal.read(boss.journal_path).records) == {}


def _pending(pkt, **mm):
    import shutil
    shutil.rmtree(pkt.pending_dir, ignore_errors=True)
    shutil.copytree(pkt.state_dir, os.path.join(pkt.pending_dir, "state"))
    with open(os.path.join(pkt.pending_dir, "summary.md"), "w") as fp:
        fp.write("Sent.\n")
    with open(os.path.join(pkt.pending_dir, "memento.md"), "w") as fp:
        fp.write(frontmatter.dump(dict({"resume": "wait request r"}, **mm), "Go on.\n"))


def test_an_approved_item_is_sent_after_the_commit(fam):
    boss = _root("boss")
    _brief(boss.state_dir, "r", "w", item="2a")
    _pending(boss, send=["r"])
    assert "not approved" in executor._validate_pending(boss)[1]
    _approve(boss, [{"item": "2a", "to": "w"}])
    mm, why = executor._validate_pending(boss)
    assert why is None and mm["send"] == ["r"]
    import shutil
    shutil.rmtree(boss.pending_dir)
    requests.queue(boss, ["r"], boss.state_dir, "boss")
    requests.queue(boss, ["r"], boss.state_dir, "boss")
    assert requests.get(boss.wpid, "r")["state"] == "queued"
    assert "approved in the plan" in requests.section(boss.wpid)
    scheduler._sync_requests(None)
    e = requests.get(boss.wpid, "r")
    assert e["state"] == "open" and _state("w") == "RUNNABLE"
    assert lineage.parent(registry.get("w"))["name"] == "boss"
    assert "already sent" in requests.may_send(boss, ["r"], boss.state_dir)


def test_approve_send_and_hear_back_through_real_steps(fam, fake, monkeypatch):
    fake("master")
    boss = _root("boss")
    executor.admin(boss, "continue", instruction="Plan it.", by="me")
    assert executor.step(boss.path).code == 0
    assert _state("boss") == "NEEDS_INPUT"
    actions.answer(boss, {"p": "yes"}, by="me")
    monkeypatch.setenv("WPK_FAKE_TO", "elsewhere")          # not what the yes named
    out = executor.step(boss.path)
    assert out.code == executor.FAILED and "not approved item 2a for packet elsewhere" in out.msg
    assert requests.entries() == []
    monkeypatch.delenv("WPK_FAKE_TO")
    assert executor.step(boss.path).code == 0
    assert _state("boss") == "SLEEPING"
    scheduler._sync_requests(None)
    assert _state("worker") == "RUNNABLE" and _state("boss") == "SLEEPING"
    _stop("worker")
    scheduler._sync_requests(None)
    assert _state("boss") == "RUNNABLE" and len(_queued()) == 1
    monkeypatch.setenv("WPK_FAKE_CLOSE", "no")              # it leaves the work lying
    out = executor.step(boss.path)
    assert out.code == executor.FAILED and "the work of worker is not closed" in out.msg
    monkeypatch.delenv("WPK_FAKE_CLOSE")
    assert executor.step(boss.path).code == 0
    assert _state("boss") == "COMPLETED" and _queued() == []
    scheduler._sync_requests(None)
    assert _state("boss") == "COMPLETED"
    assert _root("worker").load_status()[0]["lifecycle"] == "done"


def test_a_send_waits_for_a_busy_packet_and_a_refusal_is_told(fam, monkeypatch):
    boss = _root("boss")
    _brief(boss.state_dir, "r", "a", item="2a")
    requests.queue(boss, ["r"], boss.state_dir, "boss")
    requests.send_queued()
    assert requests.get(boss.wpid, "r")["state"] == "queued"     # a is RUNNABLE
    _stop("a")
    monkeypatch.setattr(requests, "send", lambda *a, **k: (_ for _ in ()).throw(
        requests.RequestError("uncommitted changes")))
    requests.send_queued()
    assert requests.get(boss.wpid, "r")["state"] == "refused"
    (n,) = _queued()
    assert n["urgent"] and "could not be sent to a: uncommitted changes" in n["text"]


def test_a_send_cut_off_is_told_not_repeated(fam):
    boss = _root("boss")
    _brief(boss.state_dir, "r", "w", item="2a")
    requests.queue(boss, ["r"], boss.state_dir, "boss")
    e = requests.get(boss.wpid, "r")
    requests._save(dict(e, state="sending"))
    requests.send_queued()
    assert requests.get(boss.wpid, "r")["state"] == "refused" and registry.get("w") is None


def test_the_record_follows_when_the_requesters_step_runs(fam):
    from work_packet.lease import Lease
    boss = _root("boss")
    _brief(boss.state_dir, "r", "w", item="2a")
    requests.queue(boss, ["r"], boss.state_dir, "boss")
    lz = Lease(boss.lease_path, 1, 1, 600).acquire()
    requests.send_queued()
    assert requests.get(boss.wpid, "r")["unrecorded"] is True
    lz.release()
    requests.sync()
    assert "unrecorded" not in requests.get(boss.wpid, "r")
    assert [r["op"] for r in journal.read(boss.journal_path).records
            if r["type"] == "request"] == ["sent"]


def test_a_step_cannot_act_as_the_owner(fam, monkeypatch, capsys):
    _stop("a", "NEEDS_INPUT", reason="Which?")
    monkeypatch.setenv("WPK_STEP", "3")
    assert cli.main(["answer", "a", "q1=yes"]) != 0
    assert cli.main(["next", "b", "-m", "More"]) != 0
    assert cli.main(["request", "send", "boss", "r"]) != 0
    assert cli.main(["handoff", "a", "-m", "go"]) != 0
    assert "owner's" in capsys.readouterr().err
    assert _state("a") == "NEEDS_INPUT"


# --- the covsight sequence, with the fake model ------------------------------------------------

def test_the_covsight_sequence(tmp_path, fake):
    """A planner parked in a session, four subs: a question, then the wrap-up."""
    project.new("planner", None, path=str(tmp_path / "planner"))
    p = registry.get("planner")
    subs = ["core", "site", "sphinx", "trust"]
    for n in subs:
        project.new(n, "Do it.\n", path=str(tmp_path / n),
                    extra={"origin": {"by": "user", "parent": p["root"]}})
    checkin.sync()

    def checkins():
        return sum(1 for r in journal.read(_root("planner").journal_path).records
                   if r["type"] == "handoff" and r["by"] == checkin.BY)

    def step():
        if _state("planner") == "RUNNABLE":
            assert executor.step(_root("planner").path).code == 0
            _set("planner", state="COMPLETED")
    _stop("site")
    checkin.sync()
    step()
    assert checkins() == 0
    _stop("sphinx", "NEEDS_INPUT", reason="Send the request?")
    checkin.sync()
    step()
    assert checkins() == 1
    executor.admin(_root("sphinx"), "handoff", note="yes", by="me")
    for n in ("core", "sphinx", "trust"):
        _stop(n)
        checkin.sync()
        step()
    assert checkins() == 2 and _queued("planner") == []
    assert checkin.sync() == []
