"""Requests: handing work to another project's agent (docs/delegation.md)."""

import json
import os

import pytest

from conftest import make_project
from work_packet import actions, executor, frontmatter, journal, notes, project, questions, \
    registry, requests
from work_packet.cli import main
from work_packet.lease import Lease
from work_packet.packet import Packet

BRIEF = """---
title: Lower reg_c register access in pssc sv-native
to: worker
repo:
  - name: pssc
    from: ~/projects/pssc
---
## Task
Make reg_c classes get read/write methods.

## Done when
`pssc compile` output has `task read`.
"""


@pytest.fixture
def req(tmp_path, fake, monkeypatch):
    """A registered requester project with the brief ``reg`` in its root's state/.
    Setup fixes fail, so the brief's ~/projects/pssc is never cloned."""
    import subprocess
    from work_packet import setup
    monkeypatch.setattr(setup, "run_fix", lambda cmd, cwd=None: subprocess.CompletedProcess(
        cmd, 1, "", "no clones in tests"))
    project.new("asker", "Do the labs.\n", path=str(tmp_path / "asker"))
    root = Packet(registry.resolve("asker"))
    os.makedirs(os.path.join(root.state_dir, "requests"))
    with open(requests.brief_path(root.state_dir, "reg"), "w") as fp:
        fp.write(BRIEF)
    return root


def _types(pkt, op=None):
    return [r for r in journal.read(pkt.journal_path).records
            if r["type"] == "request" and (op is None or r["op"] == op)]


def _finish(pkt, state="COMPLETED", outcome="reg_c lowers; pssc main at abc123"):
    meta, body = pkt.load_status()
    meta["state"] = state
    pkt.save_status(meta, body)
    with open(pkt.report_path, "w") as fp:
        fp.write(frontmatter.dump({"outcome": outcome, "deliverables": [
            {"path": "state/fix.md", "what": "What changed"}]},
            "## Outcome\nx\n## Decisions\nnone\n## Deliverables\nnone\n## Open items\nnone\n"))


def test_brief_checks(tmp_path):
    assert requests.validate({}, "x")
    assert requests.validate({"title": "t", "to": "Bad Name"}, "x")
    assert requests.validate({"title": "t", "to": "ok"}, "  ")
    assert requests.validate({"title": "t", "to": "ok", "nope": 1}, "x")
    assert requests.validate({"title": "t", "to": "ok", "repo": [{"name": "a"}]}, "x")
    assert requests.validate({"title": "t", "to": "ok", "repo": [{"name": "a", "from": "b"}]},
                             "brief") == []
    with pytest.raises(requests.RequestError, match="no brief"):
        requests.load_brief(str(tmp_path), "missing")
    assert questions.validate([{"id": "a", "q": "send?", "request": "Bad"}])
    assert questions.validate([{"id": "a", "q": "send?", "request": "reg"}]) == []


def test_send_to_a_new_project_then_deliver(req, tmp_path):
    e = requests.send(req, "reg", by="me")
    assert e["state"] == "open" and e["to"]["created"] and e["to"]["batch"] == 1
    worker = Packet(registry.resolve("worker"))
    assert os.path.dirname(os.path.dirname(worker.path)) == str(tmp_path / "asker" / "subs" / "worker")
    meta, _ = worker.load_status()
    assert meta["state"] == "PAUSED" and "a request from asker, not started" in meta["reason"]
    assert "pssc is not cloned" in meta["reason"] and "wpk doctor worker --fix" in meta["reason"]
    _, text = worker.load_memento()
    assert text.startswith("# Lower reg_c") and "request from packet" in text \
        and "Make reg_c classes" in text
    ptoml = project.load_project(str(tmp_path / "asker" / "subs" / "worker"))
    assert ptoml["setup"]["repo"] == [{"name": "pssc", "from": "~/projects/pssc"}]
    (rec,) = _types(worker, "received")
    assert rec["from"] == {"project": "asker", "wpid": req.wpid}
    (rec,) = _types(req, "sent")
    assert rec["to"]["project"] == "worker" and "path" not in rec["to"]
    with pytest.raises(requests.RequestError, match="already sent"):
        requests.send(req, "reg")

    assert requests.sync() == []                      # still PAUSED
    _finish(worker)
    ((got, msg),) = requests.sync()
    assert msg.startswith("delivered")
    (n,) = notes.queued(req)
    assert "came back from project worker" in n["text"] and "COMPLETED" in n["text"]
    assert "reg_c lowers; pssc main at abc123" in n["text"]
    assert os.path.join(worker.path, "state/fix.md") in n["text"]
    (rec,) = _types(req, "done")
    assert rec["outcome"] == "completed" and rec["note"] == n["id"]
    assert requests.get(req.wpid, "reg")["state"] == "delivered"
    assert requests.sync() == []
    assert len(notes.queued(req)) == 1


def _brief(root, rid, repo=None):
    head = "---\ntitle: Do %s\nto: %s\n" % (rid, rid)
    if repo:
        head += "repo:\n  - name: lib\n    from: %s\n" % repo
    with open(requests.brief_path(root.state_dir, rid), "w") as fp:
        fp.write(head + "---\n## Task\nIt.\n\n## Done when\nDone.\n")


def test_a_new_delegate_with_nothing_to_set_up_starts(req, tmp_path):
    """The owner's yes is enough (waiting-v1 §5.1)."""
    _brief(req, "plain")
    requests.send(req, "plain", by="me")
    worker = Packet(registry.resolve("plain"))
    meta, _ = worker.load_status()
    assert (meta["state"], meta["reason"]) == ("RUNNABLE", None)
    assert os.path.dirname(os.path.dirname(worker.path)) == str(tmp_path / "asker" / "subs" / "plain")


def test_a_new_delegate_is_cloned_then_started(req, tmp_path, monkeypatch):
    import subprocess
    from work_packet import setup
    monkeypatch.setattr(setup, "run_fix", lambda cmd, cwd=None: subprocess.run(
        cmd, shell=True, cwd=cwd, capture_output=True, text=True))
    src = tmp_path / "lib-src"
    subprocess.run(["git", "init", "-q", "-b", "main", str(src)], check=True)
    subprocess.run(["git", "-C", str(src), "-c", "user.name=t", "-c", "user.email=t@t",
                    "commit", "-q", "--allow-empty", "-m", "init"], check=True)
    _brief(req, "cloned", repo=str(src))
    requests.send(req, "cloned", by="me")
    worker = Packet(registry.resolve("cloned"))
    assert worker.load_status()[0]["state"] == "RUNNABLE"
    assert os.path.isdir(str(tmp_path / "asker" / "subs" / "cloned" / "work" / "lib" / ".git"))


def test_a_sleeping_requester_wakes(req):
    requests.send(req, "reg")
    meta, body = req.load_status()
    meta.update(state="SLEEPING", wake_at="2026-10-30T00:00:00Z")
    req.save_status(meta, body)
    _finish(Packet(registry.resolve("worker")), state="FAILED")
    requests.sync()
    assert req.load_status()[0]["state"] == "RUNNABLE"
    assert "FAILED" in notes.queued(req)[0]["text"]


def test_a_requester_waiting_on_all_sleeps_until_the_last(req):
    """resume: wait request a, request b: one result back is not enough (waiting-v1 §4)."""
    requests.send(req, "reg")
    meta, body = req.load_status()
    meta.update(state="SLEEPING", wake_at="2026-10-30T00:00:00Z",
                waiting_on=["request:reg", "request:other"], wait_mode="all")
    req.save_status(meta, body)
    _finish(Packet(registry.resolve("worker")))
    requests.sync()
    assert requests.get(req.wpid, "reg")["state"] == "delivered"
    assert req.load_status()[0]["state"] == "SLEEPING" and len(notes.queued(req)) == 1
    meta, body = req.load_status()
    meta.update(wait_mode="any")
    req.save_status(meta, body)
    from work_packet import executor as ex
    assert ex._due(req, req.load_status()[0], ex.clock.now())


def test_a_running_step_holds_the_record_not_the_note(req):
    requests.send(req, "reg")
    _finish(Packet(registry.resolve("worker")))
    lz = Lease(req.lease_path, 1, 1, 60).acquire()
    try:
        ((_, msg),) = requests.sync()
        assert "waits" in msg
        assert requests.get(req.wpid, "reg")["state"] == "delivering"
        assert len(notes.queued(req)) == 1 and _types(req, "done") == []
    finally:
        lz.release()
    ((_, msg),) = requests.sync()
    assert msg.startswith("delivered")
    assert len(notes.queued(req)) == 1 and len(_types(req, "done")) == 1


def test_send_to_an_existing_project_is_its_next_batch(req, tmp_path):
    project.new("worker", "Old work.\n", path=str(tmp_path / "w"))
    worker = Packet(registry.resolve("worker"))
    with pytest.raises(requests.RequestError, match="RUNNABLE"):
        requests.send(req, "reg", to="worker")   # the owner names it: any packet will do
    assert requests.get(req.wpid, "reg")["state"] == "sending"
    _finish(worker)                                   # batch 1 done: not this request's
    e = requests.send(req, "reg", to="worker")
    assert e["to"]["batch"] == 2 and not e["to"]["created"]
    assert worker.load_status()[0]["state"] == "RUNNABLE"
    assert requests.sync() == []
    _finish(worker)
    assert requests.sync()[0][1].startswith("delivered")


def test_uncommitted_changes_refuse_the_send_unless_forced(req, tmp_path, monkeypatch):
    from work_packet import workspace
    project.new("worker", "Old work.\n", path=str(tmp_path / "w"))
    worker = Packet(registry.resolve("worker"))
    _finish(worker)
    monkeypatch.setattr(workspace, "dirty", lambda pkt: {"pssc": ["?? packages"]})
    with pytest.raises(requests.RequestError, match="uncommitted.*--force"):
        requests.send(req, "reg", to="worker")
    assert main(["request", "send", "asker", "reg", "--to", "worker", "--force"]) == 0
    assert worker.load_status()[0]["state"] == "RUNNABLE"
    assert requests.get(req.wpid, "reg")["state"] == "open"


def test_external_and_done_by_hand(req):
    assert main(["request", "send", "asker", "reg", "--external", "an interactive session"]) == 0
    assert registry.get("worker") is None
    with pytest.raises(requests.RequestError, match="give the result"):
        requests.done(req, "reg", " ")
    assert main(["request", "done", "asker", "reg", "-m", "Fixed in pssc 1f2e3d."]) == 0
    (n,) = notes.queued(req)
    assert "outside wpk: an interactive session" in n["text"] and "1f2e3d" in n["text"]
    assert _types(req, "done")[0]["outcome"] == "by hand"
    with pytest.raises(requests.RequestError, match="already delivered"):
        requests.done(req, "reg", "again")


def test_answering_yes_sends_it(req):
    meta, body = req.load_status()
    meta.update(state="NEEDS_INPUT", reason="Send request reg?")
    req.save_status(meta, body)
    with open(req.memento_path, "w") as fp:
        fp.write(frontmatter.dump({"resume": "now", "ask": [
            {"id": "pssc", "q": "Send request reg?", "recommend": "yes", "request": "reg"}]},
            "Use the workaround meanwhile.\n"))
    out = actions.answer(req, take_recommendations=True, by="me")
    assert out.code == 0 and "sent request reg to project worker" in out.msg
    assert req.load_status()[0]["state"] == "RUNNABLE"
    assert registry.get("worker") is not None


def test_a_question_naming_a_missing_brief_is_rejected(tmp_path):
    proj, root = make_project(tmp_path)
    os.makedirs(os.path.join(root.pending_dir, "state"))
    with open(os.path.join(root.pending_dir, "summary.md"), "w") as fp:
        fp.write("Asked.\n")
    with open(os.path.join(root.pending_dir, "memento.md"), "w") as fp:
        fp.write(frontmatter.dump({"resume": "now", "ask": [
            {"id": "a", "q": "Send?", "request": "reg"}]}, "Then go on.\n"))
    _, why = executor._validate_pending(root)
    assert "ask a: no brief state/requests/reg.md" in why
    os.makedirs(os.path.join(root.pending_dir, "state", "requests"))
    with open(requests.brief_path(os.path.join(root.pending_dir, "state"), "reg"), "w") as fp:
        fp.write(BRIEF)
    assert executor._validate_pending(root) == (
        {"resume": "now", "ask": [{"id": "a", "q": "Send?", "request": "reg"}]}, None)


def test_the_step_prompt_lists_requests(req, capsys):
    requests.send(req, "reg")
    proj = os.path.dirname(os.path.dirname(req.path))
    executor.step(proj)
    text = open(os.path.join(req.step_dir(1), "prompt.md")).read()
    assert "## Requests" in text and "`reg` (Lower reg_c" in text and "; out" in text
    assert main(["request", "list"]) == 0
    assert "open" in capsys.readouterr().out
    assert main(["show", "worker"]) == 0
    assert "from asker" in capsys.readouterr().out


def test_the_prompt_shows_the_delegates_live_state(req):
    """A stalled delegate says so, so the requester does not wait on it (waiting-v1 §5.2)."""
    requests.send(req, "reg")
    worker = Packet(registry.resolve("worker"))
    meta, body = worker.load_status()
    meta.update(state="PAUSED", reason="check the setup")
    worker.save_status(meta, body)
    text = requests.section(req.wpid)
    assert "; out; delegate PAUSED at step 0 (check the setup): nobody is working" in text
    meta.update(state="RUNNABLE", reason=None)
    worker.save_status(meta, body)
    text = requests.section(req.wpid)
    assert "; out; delegate RUNNABLE at step 0" in text and "nobody" not in text
    _finish(worker)
    requests.sync()
    assert "delegate" not in requests.section(req.wpid)     # back: the note has the result


def test_cancel_a_request_whose_delegate_never_ran(req, capsys):
    requests.send(req, "reg")
    worker = Packet(registry.resolve("worker"))
    assert main(["request", "cancel", req.wpid[:8], "reg", "-r", "done in-step"]) == 0
    assert "delegate %s paused; it never ran" % worker.wpid[:8] in capsys.readouterr().out
    e = requests.get(req.wpid, "reg")
    assert (e["state"], e["reason"]) == ("cancelled", "done in-step")
    meta, _ = worker.load_status()
    assert meta["state"] == "PAUSED" and "request reg cancelled by" in meta["reason"]
    assert [r["reason"] for r in _types(req, "cancelled")] == ["done in-step"]
    assert len(_types(worker, "cancelled")) == 1
    assert "cancelled by the owner (done in-step): do not wait" in requests.section(req.wpid)
    assert requests.sync() == []
    with pytest.raises(requests.RequestError, match="nothing to cancel"):
        requests.cancel(req, "reg")


def test_cancel_leaves_a_delegate_that_has_run(req):
    _brief(req, "plain")
    requests.send(req, "plain")
    worker = Packet(registry.resolve("plain"))
    meta, body = worker.load_status()
    meta.update(step=2)
    worker.save_status(meta, body)
    _, what = requests.cancel(req, "plain", reason="not needed")
    assert "RUNNABLE at step 2; left alone" in what
    assert worker.load_status()[0]["state"] == "RUNNABLE"


def test_tick_delivers(req):
    from work_packet import scheduler
    requests.send(req, "reg")
    _finish(Packet(registry.resolve("worker")))
    scheduler._sync_requests(None)
    assert requests.get(req.wpid, "reg")["state"] == "delivered"
    assert json.loads(open(requests._ipath(req.wpid, "reg")).read())["delivered"]


def test_a_new_delegate_is_a_sub_packet_on_the_requesters_board(req, tmp_path):
    from work_packet import lineage
    registry.new_board("cov")
    registry.move("asker", "cov")
    requests.send(req, "reg", by="me")
    w = registry.get("worker")
    assert registry.board_of(w) == "cov"
    assert lineage.parent(w)["name"] == "asker"
    o = project.load_project(w["path"])["origin"]
    assert o["parent"] == registry.get("asker")["root"] and o["by"] == "packet:" + req.wpid
    assert o["made"] == "new"


def test_an_existing_delegate_keeps_its_board_and_parent(req, tmp_path):
    from work_packet import lineage
    registry.new_board("cov")
    registry.move("asker", "cov")
    project.new("worker", "Old work.\n", path=str(tmp_path / "w"))
    _finish(Packet(registry.resolve("worker")))
    requests.send(req, "reg", to="worker")
    w = registry.get("worker")
    assert registry.board_of(w) == "main" and lineage.parent(w) is None


# --- kept in the packet that asked (docs/sub-packets.md §10) ------------------------------

def _sub(req, rid="plain", to=None):
    _brief(req, rid)
    if to:
        p = requests.brief_path(req.state_dir, rid)
        text = open(p).read()
        with open(p, "w") as fp:
            fp.write(text.replace("to: %s\n" % rid, "to: %s\n" % to))
    e = requests.send(req, rid, by="me")
    return registry.get(e["to"]["project"]), Packet(e["to"]["path"])


def _cards():
    from work_packet.dash import data
    cols, _ = data.board()
    return cols, {c["name"]: c for v in cols.values() for c in v}


def test_a_request_is_kept_in_the_packet_that_sent_it(req, tmp_path):
    from work_packet import check, layout, lineage
    me = registry.get("asker")
    e, _ = _sub(req)
    assert e["path"] == os.path.join(me["path"], "subs", "plain") and e["within"] == me["root"]
    assert layout.is_inside(e["path"]) and not layout.is_inside(me["path"])
    assert [x["name"] for x in lineage.inside(me)] == ["plain"]
    assert sorted(os.listdir(tmp_path / "asker")).count("subs") == 1
    assert not (tmp_path / "plain").exists()
    assert not [i for i in check.check().errors if "subs" in i.path or "projects" in i.path]


def test_a_name_someone_else_has_is_not_theirs_to_get(req, tmp_path):
    project.new("worker", "Old work.\n", path=str(tmp_path / "w"))
    other = Packet(registry.resolve("worker"))
    _finish(other)
    e = requests.send(req, "reg")
    assert e["to"]["project"] == "asker-worker" and e["to"]["created"]
    assert other.load_status()[0]["state"] == "COMPLETED"
    mine = Packet(e["to"]["path"])
    _finish(mine)
    requests.sync()
    _brief(req, "again")                    # the same `to` finds the same sub-packet
    p = requests.brief_path(req.state_dir, "again")
    text = open(p).read().replace("to: again\n", "to: worker\n")
    with open(p, "w") as fp:
        fp.write(text)
    e = requests.send(req, "again")
    assert e["to"]["project"] == "asker-worker" and e["to"]["batch"] == 2


def test_the_board_shows_only_the_parents_card(req):
    _, sub = _sub(req)
    cols, cards = _cards()
    assert set(cards) == {"asker"} and [k["name"] for k in cards["asker"]["inner"]] == ["plain"]
    assert cards["asker"]["subs"]["n"] == 1 and cards["asker"]["column"] != "Needs you"

    meta, body = sub.load_status()          # its question is still seen, on that card
    meta.update(state="NEEDS_INPUT", reason="which one?")
    sub.save_status(meta, body)
    from work_packet import notify
    from work_packet.dash import data
    cols, cards = _cards()
    assert [c["name"] for c in cols["Needs you"]] == ["asker"]
    ov = data.overview(cols, [], data.side(None, cols, []), {})
    assert [a["card"]["name"] for a in ov["attention"] if a["kind"] == "needs"] == ["plain"]
    assert ov["tiles"]["needs"] == 1 and ov["boards"][0]["n"] == 1
    assert [i["project"] for i in notify.items(cols) if i["type"] == "question"] == ["plain"]


def test_a_sub_whose_parent_is_gone_gets_its_own_card(req):
    _sub(req)
    registry.unregister("asker")
    assert set(_cards()[1]) == {"plain"}


def test_ps_lists_it_under_its_parent(req, capsys):
    project.new("bee", "x\n", path=os.path.join(os.path.dirname(registry.get("asker")["path"]), "b"))
    _sub(req, "aaa")
    assert main(["ps"]) == 0
    assert [ln.split("  ")[0] or ln[:5] for ln in capsys.readouterr().out.splitlines()[1:]] == [
        "asker", "  aaa", "bee"]


def test_it_moves_with_its_parent(req):
    registry.new_board("cov")
    _sub(req)
    registry.move("asker", "cov")
    assert registry.board_of(registry.get("plain")) == "cov"


def test_marking_the_parent_done_closes_it(req):
    _, a = _sub(req, "one")
    _, b = _sub(req, "two")
    _finish(a)
    _finish(req)
    lz = Lease(b.lease_path, 1, 0, 60).acquire()
    out = executor.mark(req, "done", by="me")
    assert out.code == executor.LEASED and "two has a step running" in out.msg
    assert req.load_status()[0].get("lifecycle", "open") == "open"
    lz.release()
    out = executor.mark(req, "done", by="me")
    assert out.code == executor.OK and "one done, two dropped" in out.msg
    assert a.load_status()[0]["lifecycle"] == "done"
    m = b.load_status()[0]
    assert (m["lifecycle"], m["state"]) == ("dropped", "PAUSED")


def test_closing_the_parent_closes_it_and_reopening_brings_it_back(req):
    from work_packet import closeout
    _, sub = _sub(req)
    _finish(req)
    _finish(sub)
    rec = closeout.close(registry.get("asker"), by="me")
    assert registry.get("plain") is None and registry.get("asker") is None
    assert len(rec["inside"]) == 1 and sub.load_status()[0]["lifecycle"] == "done"
    closeout.reopen(rec["id"])
    assert registry.get("plain")["within"] == registry.get("asker")["root"]


def test_a_running_sub_stops_the_close_and_nothing_is_closed(req):
    from work_packet import closeout
    _sub(req, "one")
    _, two = _sub(req, "two")
    lz = Lease(two.lease_path, 1, 0, 60).acquire()
    for stop in (False, True):
        with pytest.raises(closeout.CloseError, match="two: a step is running"):
            closeout.close(registry.get("asker"), by="me", stop=stop)
    lz.release()
    assert {e["name"] for e in registry.entries()} == {"asker", "one", "two"}


def test_deleting_the_parent_keeps_its_subs_commits(req):
    import subprocess
    from work_packet import closeout
    e, sub = _sub(req)
    repo = os.path.join(sub.path, "work", "dep")
    os.makedirs(repo)
    git = ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for a in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "work"]):
        subprocess.run(git + a, check=True)
    _finish(req)
    _finish(sub)
    with open(os.path.join(repo, "loose"), "w") as fp:
        fp.write("x")
    with pytest.raises(closeout.CloseError, match="deleting would lose"):
        closeout.close(registry.get("asker"), by="me", delete=True)
    assert registry.get("plain") is not None
    os.unlink(os.path.join(repo, "loose"))
    rec = closeout.close(registry.get("asker"), by="me", delete=True)
    assert [b["commits"] for b in rec["bundles"]] == [1] and os.path.isfile(
        rec["bundles"][0]["file"])
    assert not os.path.exists(e["path"])


def test_git_in_a_sub_does_not_find_the_parents_repo(req, monkeypatch):
    """A step's folder there is inside the parent's clone, which it must not commit to."""
    import subprocess
    me = registry.get("asker")
    subprocess.run(["git", "init", "-q", me["path"]], check=True)
    _, sub = _sub(req)
    seen = {}

    def model(pkt, st, h, spec, env, *a):
        seen.update(env)
        raise RuntimeError("far enough")
    monkeypatch.setattr(executor, "_model", model)
    with pytest.raises(RuntimeError):
        executor.step(sub.path)
    run = lambda env: subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=sub.path,
                                     env=env, capture_output=True, text=True).returncode
    plain = {k: v for k, v in seen.items() if k != "GIT_CEILING_DIRECTORIES"}
    assert run(plain) == 0 and run(seen) != 0


def test_ivpm_rules_reach_the_steps_of_an_ivpm_workspace(req):
    proj = registry.get("asker")["path"]
    assert not any("IVPM" in n[0] for n in executor._wider_notes(proj))
    d = os.path.join(req.path, "work", "repo")
    os.makedirs(d)
    open(os.path.join(d, "ivpm.yaml"), "w").close()
    title, text = executor._wider_notes(proj)[0]
    assert "IVPM" in title and "Branch first" in text


def test_the_board_page_links_a_subs_question(req):
    import re
    from starlette.testclient import TestClient
    from work_packet.dash.app import create_app
    _, sub = _sub(req)
    meta, body = sub.load_status()
    meta.update(state="NEEDS_INPUT", reason="which one?")
    sub.save_status(meta, body)
    with TestClient(create_app(), base_url="http://127.0.0.1") as c:
        page, home = c.get("/b/main"), c.get("/")
        family = c.get("/b/main?parent=asker").text
    assert page.status_code == home.status_code == 200
    assert re.findall(r'id="card-([\w-]+)"', page.text) == ["asker"]
    assert '<a href="/p/plain#answer">↳ plain</a>: which one?' in page.text
    assert "/p/plain" in home.text
    assert sorted(re.findall(r'id="card-([\w-]+)"', family)) == ["asker", "plain"]
