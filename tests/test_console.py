"""The board's console, C1 (docs/console.md): slash commands scoped to the page."""

import pytest

from test_dash_tasks import _client, _new
from work_packet import executor
from work_packet.dash import console


@pytest.fixture(autouse=True)
def _cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)          # project.new puts projects in the cwd


def _state(pkt):
    return pkt.load_status()[0]["state"]


def _run(c, line, path="/"):
    r = c.post("/console/cmd", json={"line": line, "path": path})
    assert r.status_code == 200
    return r.json()


def test_scope_of():
    assert console.scope_of("/")["kind"] == "server"
    assert console.scope_of("/runs/abc") == dict(kind="server", project=None, wpid=None,
                                                  step=None, run="abc")
    for tab in ("", "/tasks", "/steps", "/cost", "/settings", "/compose"):
        sc = console.scope_of("/p/my%20proj" + tab)
        assert (sc["kind"], sc["project"], sc["wpid"]) == ("project", "my proj", None)
    sc = console.scope_of("/p/a/wp1/live")
    assert (sc["kind"], sc["wpid"], sc["step"]) == ("packet", "wp1", None)
    sc = console.scope_of("/p/a/wp1/0003")
    assert (sc["kind"], sc["wpid"], sc["step"]) == ("packet", "wp1", "0003")


def test_help_and_commands(tmp_path, fake):
    c = _client()
    r = _run(c, "/help", "/")
    assert r["ok"] and "not about a project" in r["text"]
    assert any(l["text"].startswith("/pause ") for l in r["lines"])
    assert _run(c, "/help note")["text"].startswith("/note ")
    assert not _run(c, "/nosuch")["ok"]
    assert not _run(c, "why is it stuck?")["ok"]            # no agent in this client
    names = {x["name"]: x["changes"] for x in c.get("/console/commands").json()}
    assert names["show"] is False and names["pause"] is True


def test_show_scoped_to_the_page(tmp_path, fake):
    e, pkt = _new("a")
    c = _client()
    r = _run(c, "/show", "/")
    assert not r["ok"] and "name a project" in r["text"]
    r = _run(c, "/show", "/p/a")
    assert r["ok"] and r["text"].startswith("a · ") and r["href"] == "/p/a"
    r = _run(c, "/show", "/p/a/" + pkt.wpid)
    assert r["ok"] and "RUNNABLE" in r["text"] and r["href"] == "/p/a/" + pkt.wpid
    # by name, by packet id prefix (from anywhere), and project/prefix
    assert _run(c, "/show a")["href"] == "/p/a"
    assert _run(c, "/show " + pkt.wpid[:6])["href"] == "/p/a/" + pkt.wpid
    assert _run(c, "/show a/" + pkt.wpid[:6])["href"] == "/p/a/" + pkt.wpid
    assert not _run(c, "/show nothere")["ok"]
    r = _run(c, "/open a")
    assert r["go"] and r["href"] == "/p/a"


def test_pause_resume_packet_and_project(tmp_path, fake):
    e, pkt = _new("a")
    c = _client()
    page = "/p/a/" + pkt.wpid
    assert _run(c, "/pause", page)["ok"] and _state(pkt) == "PAUSED"
    assert _run(c, "/resume", page)["ok"] and _state(pkt) == "RUNNABLE"
    r = _run(c, "/pause", "/p/a")
    assert r["ok"] and r["text"] == "a: paused 1 packet" and _state(pkt) == "PAUSED"
    assert _run(c, "/resume a", "/")["ok"] and _state(pkt) == "RUNNABLE"
    # a pause waiting on a running step, and taking it back
    executor.request_pause(pkt, by="me")
    assert "pause requested" in " ".join(l["text"] for l in _run(c, "/show", page)["lines"])
    assert _run(c, "/keep", page)["ok"] and executor.pause_request(pkt) is None
    assert not _run(c, "/keep", "/p/a")["ok"]               # needs a packet


def test_note_and_handoff(tmp_path, fake):
    e, pkt = _new("a")
    c = _client()
    assert not _run(c, "/note", "/p/a/" + pkt.wpid)["ok"]
    r = _run(c, '/note @%s "look at the log first"' % pkt.wpid[:6], "/")
    assert r["ok"], r
    from work_packet import notes
    assert any("look at the log first" in (n.get("text") or "") for n in notes.queued(pkt))
    assert not _run(c, "/note @a/x @b hi")["ok"]            # one @target


def test_answer_needs_answers(tmp_path, fake):
    e, pkt = _new("a")
    c = _client()
    r = _run(c, "/answer", "/p/a/" + pkt.wpid)
    assert not r["ok"] and "id=text" in r["text"]
    r = _run(c, "/questions", "/p/a/" + pkt.wpid)
    assert r["ok"] and "no open questions" in r["text"]


def test_stop_needs_a_project(tmp_path, fake):
    e, pkt = _new("a")
    c = _client()
    assert not _run(c, "/stop %s" % pkt.wpid[:6])["ok"]


def test_drawer_on_every_page(tmp_path, fake):
    e, pkt = _new("a")
    c = _client()
    for url in ("/", "/p/a", "/p/a/" + pkt.wpid, "/runs"):
        html = c.get(url).text
        assert 'id="console"' in html and "/static/console.js" in html, url
    assert c.get("/static/console.js").status_code == 200


# --- C2: the agent ------------------------------------------------------------

def _agent_client(tmp_path, fake):
    import os
    from work_packet.dash.agent import Agents
    fake("console")
    ag = Agents(os.environ["WPK_HOME"])
    return _client(agents=ag), ag


def _events(ag, cid, k=None):
    return [e for e in ag.transcript(cid) if k is None or e["k"] == k]


def test_ask_the_agent_in_the_project_dir(tmp_path, fake):
    import json
    import os
    from work_packet import layout
    e, pkt = _new("a")
    argv = tmp_path / "argv.jsonl"
    os.environ["WPK_FAKE_ARGV"] = str(argv)
    try:
        c, ag = _agent_client(tmp_path, fake)
        r = _run(c, "why is it stuck?", "/p/a/" + pkt.wpid)
        assert r["ok"] and r["asked"], r
        cid = r["conv"]
        ag.wait(cid)
        say = _events(ag, cid, "say")
        assert say and "You asked: why is it stuck?" in say[0]["text"]
        assert "model sonnet" in say[0]["text"]
        assert "cwd %s" % layout.packet_folder(e["path"]) in say[0]["text"]
        end = _events(ag, cid, "end")[-1]
        assert end["ok"] and end["cost"] > 0
        m = ag.get(cid)
        assert m["scope"] == "p/a/" + pkt.wpid and m["started"] and m["turns"] == 1
        assert m["title"] == "why is it stuck?"
        primer = open(os.path.join(ag.root(), cid, "primer.md")).read()
        assert pkt.wpid in primer and "/pause" in primer and "RUNNABLE" in primer
        # the second question resumes the same session, read-only tools only
        _run(c, "and now?", "/p/a/" + pkt.wpid)
        ag.wait(cid)
        first, second = [json.loads(ln) for ln in argv.read_text().splitlines()]
        assert first[first.index("--session-id") + 1] == m["session"]
        assert second[second.index("--resume") + 1] == m["session"]
        assert first[first.index("--permission-mode") + 1] == "dontAsk"
        assert first[first.index("--tools") + 1] == "Read,Grep,Glob,Bash"
        allowed = first[first.index("--allowedTools") + 1]
        assert "Bash(wpk show *)" in allowed and "Edit" not in allowed
        assert ag.get(cid)["turns"] == 2
    finally:
        os.environ.pop("WPK_FAKE_ARGV", None)


def test_a_session_claude_deleted_starts_afresh(tmp_path, fake, monkeypatch):
    import json
    import os
    e, pkt = _new("a")
    argv = tmp_path / "argv.jsonl"
    monkeypatch.setenv("WPK_FAKE_ARGV", str(argv))
    c, ag = _agent_client(tmp_path, fake)
    fake("console", "lost")
    cid = _run(c, "why is it stuck?", "/p/a/" + pkt.wpid)["conv"]
    ag.wait(cid)
    old = ag.get(cid)["session"]
    _run(c, "and now?", "/p/a/" + pkt.wpid)
    ag.wait(cid)
    first, lost, again = [json.loads(ln) for ln in argv.read_text().splitlines()]
    assert lost[lost.index("--resume") + 1] == old
    new = again[again.index("--session-id") + 1]
    assert new != old and ag.get(cid)["session"] == new and ag.get(cid)["started"]
    assert "--resume" not in again
    primer = open(os.path.join(ag.root(), cid, "primer.md")).read()
    assert "Earlier in this conversation" in primer and "Person: why is it stuck?" in primer
    assert "and now?" not in primer.split("Earlier in this conversation")[1]
    assert [x["ok"] for x in _events(ag, cid, "end")] == [True, True]
    assert "has expired" in _events(ag, cid, "note")[0]["text"]
    assert len(_events(ag, cid, "ask")) == 2


def test_conversations_per_scope(tmp_path, fake):
    e, pkt = _new("a")
    c, ag = _agent_client(tmp_path, fake)
    r1 = _run(c, "/show", "/p/a")                       # commands go in the conversation too
    r2 = _run(c, "/show", "/p/a/" + pkt.wpid)
    r3 = _run(c, "/help", "/")
    assert len({r1["conv"], r2["conv"], r3["conv"]}) == 3
    assert _run(c, "/show", "/p/a/tasks")["conv"] == r1["conv"]
    cmd = _events(ag, r1["conv"], "cmd")
    assert [x["line"] for x in cmd] == ["/show", "/show"] and cmd[0]["out"]["ok"]
    got = c.get("/console/conv", params={"path": "/p/a"}).json()
    assert got["conv"]["id"] == r1["conv"] and len(got["events"]) == 2
    assert c.get("/console/conv", params={"path": "/p/b"}).json()["conv"] is None
    # /new, /sessions, and back
    n = _run(c, "/new", "/p/a")
    assert n["ok"] and n["conv"] != r1["conv"]
    assert c.get("/console/conv", params={"path": "/p/a"}).json()["conv"]["id"] == n["conv"]
    s = _run(c, "/sessions", "/p/a")
    assert len(s["lines"]) == 2 and s["lines"][0]["text"].startswith("* " + n["conv"])
    back = _run(c, "/sessions " + r1["conv"].split("-")[-1], "/p/a")
    assert back["ok"] and back["conv"] == r1["conv"]
    assert c.get("/console/conv", params={"path": "/p/a"}).json()["conv"]["id"] == r1["conv"]


def test_model_and_server_scope(tmp_path, fake):
    from work_packet.dash import agent
    c, ag = _agent_client(tmp_path, fake)
    assert _run(c, "/model")["text"] == "model: sonnet"
    r = _run(c, "/model opus")
    assert r["ok"] and r["model"] == "opus"
    assert not _run(c, "/model 'x; rm'")["ok"]
    r = _run(c, "what is the server doing?", "/runs")
    ag.wait(r["conv"])
    say = _events(ag, r["conv"], "say")[0]["text"]
    assert "model opus" in say
    assert "cwd %s" % (agent.source_repo() or ag.home) in say


def test_cancel_and_busy(tmp_path, fake):
    import time
    c, ag = _agent_client(tmp_path, fake)
    assert not _run(c, "/cancel")["ok"]                 # nothing to stop
    r = _run(c, "please sleep")
    cid = r["conv"]
    assert ag.busy(cid)
    b = _run(c, "another")                               # goes next...
    assert b["ok"] and b["queued"]
    assert _run(c, "/cancel")["ok"]                      # ...unless you cancel
    t0 = time.time()
    ag.wait(cid, 15)
    assert not ag.busy(cid) and time.time() - t0 < 10
    end = _events(ag, cid, "end")[-1]
    assert not end["ok"] and end["error"] == "cancelled"
    assert len(_events(ag, cid, "end")) == 1
    assert "not sent: 1 message" in _events(ag, cid, "note")[-1]["text"]


def test_sent_while_it_answers_goes_next(tmp_path, fake):
    c, ag = _agent_client(tmp_path, fake)
    cid = _run(c, "take a nap")["conv"]
    assert _run(c, "Oh, and open it")["queued"]
    assert _run(c, "at look size")["queued"]
    ag.wait(cid, 30)
    asks = _events(ag, cid, "ask")
    assert [a.get("queued", False) for a in asks] == [False, True, True]
    ends = _events(ag, cid, "end")
    assert len(ends) == 2 and all(e["ok"] for e in ends)
    says = _events(ag, cid, "say")
    assert "Oh, and open it\n\nat look size" in says[-1]["text"]      # together, in one turn
    assert not ag.busy(cid)


def test_ask_holds_what_changes(tmp_path, fake):
    e, pkt = _new("a")
    c, ag = _agent_client(tmp_path, fake)
    page = "/p/a/" + pkt.wpid
    assert _run(c, "/rw", page)["access"] == "rw"
    cid = _run(c, "please choose", page)["conv"]
    ag.wait(cid, 30)
    say = _events(ag, cid, "say")[-1]
    assert [(p["line"], p["auto"], p.get("hold", False)) for p in say["props"]] == [
        ("/pause", True, False), ("/ask Pause it now? | yes | not yet", True, True)]
    cmds = _events(ag, cid, "cmd")
    assert {x["line"] for x in cmds if x.get("auto")} == {"/ask Pause it now? | yes | not yet"}
    assert cmds[-1]["out"] == {"ok": True, "cmd": "ask", "text": "Pause it now?", "lines": [],
                               "choices": ["yes", "not yet"]}
    held = _events(ag, cid, "held")
    assert {h["line"] for h in held} == {"/pause"} and held[-1]["ref"] == say["id"] + ":0"
    assert _state(pkt) != "PAUSED"                        # it waits for the answer


def test_ask_parses_as_written():
    r = console.run("/ask Which board's folder? | psstools | verilator", {}, None)
    assert r["ok"] and r["text"] == "Which board's folder?"
    assert r["choices"] == ["psstools", "verilator"]
    assert not console.run("/ask", {}, None)["ok"]
    got = console.proposed("Hmm.\n/ask Isn't it this one? | yes | no\n")
    assert got[0]["hold"] and got[0]["auto"] and not got[0]["changes"]


def test_ws_streams_the_reply(tmp_path, fake):
    import json
    import os
    import warnings
    from starlette.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    from work_packet.dash.agent import Agents
    from work_packet.dash.app import create_app
    from work_packet.dash.guard import Guard, csrf_token
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    fake("console")
    ag = Agents(os.environ["WPK_HOME"])
    secret = b"k" * 32
    token = csrf_token(secret)
    g = Guard(create_app(agents=ag), "loopback", secret, local_user="alice")
    base = "http://127.0.0.1:7878"
    hdr = {"origin": base, "x-csrf-token": token}
    with TestClient(g, base_url=base, client=("127.0.0.1", 50000)) as c:
        r = c.post("/console/cmd", json={"line": "/help", "path": "/"}, headers=hdr).json()
        cid = r["conv"]
        url = "ws://127.0.0.1:7878/console/ws/" + cid
        with c.websocket_connect(url, headers={"origin": base}) as ws:
            ws.send_text(json.dumps({"token": "nope"}))
            with pytest.raises(WebSocketDisconnect) as ex:
                ws.receive_text()
            assert ex.value.code == 1008
        with c.websocket_connect(url + "?since=0", headers={"origin": base}) as ws:
            ws.send_text(json.dumps({"token": token}))
            assert json.loads(ws.receive_text()) == {"k": "busy", "on": False}
            assert json.loads(ws.receive_text())["k"] == "cmd"          # replayed
            c.post("/console/cmd", json={"line": "hello there", "path": "/"}, headers=hdr)
            got = []
            while not got or got[-1] != {"k": "busy", "on": False}:
                got.append(json.loads(ws.receive_text()))
            kinds = [x["k"] for x in got]
            assert kinds[0] == "ask" and "say" in kinds and "end" in kinds
            assert any("hello there" in x.get("text", "") for x in got if x["k"] == "say")
            assert all("parts" in x for x in got if x["k"] == "say")     # rendered


def test_without_the_agent_slash_only(tmp_path, fake):
    c = _client()
    r = _run(c, "hello?")
    assert not r["ok"] and "slash commands only" in r["text"]
    assert c.get("/console/conv").json() == {"conv": None, "events": [], "agent": False}


# --- C3: proposals, history, /packet --------------------------------------------

def test_proposed_commands():
    got = console.proposed("Look:\n\n    /show a1\n`/pause`\n/model opus\n/nosuch x\n"
                           "a path /tmp/x\n$ /note @a1 'hi there'\n//comment")
    assert [(p["at"], p["line"], p["auto"]) for p in got] == [
        (2, "/show a1", True), (3, "/pause", False), (7, "/note @a1 'hi there'", False)]
    assert [p["i"] for p in got] == [0, 1, 2]


def test_agent_proposals_run_or_wait(tmp_path, fake):
    e, pkt = _new("a")
    c, ag = _agent_client(tmp_path, fake)
    page = "/p/a/" + pkt.wpid
    r = _run(c, "please propose something", page)
    cid = r["conv"]
    ag.wait(cid)
    say = _events(ag, cid, "say")[0]
    assert [p["line"] for p in say["props"]] == ["/show", "/pause"]
    auto = [x for x in _events(ag, cid, "cmd") if x.get("auto")]
    assert auto and auto[0]["line"] == "/show" and auto[0]["out"]["ok"]
    assert auto[0]["ref"] == say["id"] + ":0"
    assert "RUNNABLE" in auto[0]["out"]["text"]
    assert _state(pkt) == "RUNNABLE"                      # /pause waits for a click
    # a click runs it, recorded against the proposal; a dismissal is recorded too
    ref = say["id"] + ":1"
    out = c.post("/console/cmd", json={"line": "/pause", "path": page, "ref": ref}).json()
    assert out["ok"] and out["t"] and _state(pkt) == "PAUSED"
    assert [x for x in _events(ag, cid, "cmd") if x.get("ref") == ref][0]["line"] == "/pause"
    other = _events(ag, cid, "say")[1]
    d = c.post("/console/cmd", json={"line": "", "path": page,
                                     "decline": other["id"] + ":1"}).json()
    assert d["declined"] and _events(ag, cid, "decline")[0]["ref"] == other["id"] + ":1"
    # the transcript page shows what became of each proposal
    html = c.get("/console/c/" + cid).text
    assert "please propose something" in html and "ran at once" in html
    assert "declined" in html and "/pause" in html


def test_history_pages(tmp_path, fake):
    e, pkt = _new("a")
    c, ag = _agent_client(tmp_path, fake)
    r1 = _run(c, "about the project", "/p/a")
    r2 = _run(c, "about the packet", "/p/a/" + pkt.wpid)
    r3 = _run(c, "about the server", "/")
    for r in (r1, r2, r3):
        ag.wait(r["conv"])
    html = c.get("/console").text
    assert all(t in html for t in ("about the project", "about the packet", "about the server"))
    proj = c.get("/p/a/console").text
    assert "about the project" in proj and "about the packet" in proj
    assert "about the server" not in proj and 'class="on" aria-current="page">Console' in proj
    pk = c.get("/p/a/" + pkt.wpid).text
    assert "/console/c/" + r2["conv"] in pk and "/console/c/" + r1["conv"] not in pk
    assert c.get("/console/c/nope").status_code == 404
    assert console.scope_of("/p/a/console")["kind"] == "project"


def test_packet_from_the_conversation(tmp_path, fake):
    import urllib.parse
    e, pkt = _new("a")
    c, ag = _agent_client(tmp_path, fake)
    assert not _run(c, "/packet", "/p/a")["ok"]            # nothing to draft from
    r = _run(c, "why is the build slow?", "/p/a")
    ag.wait(r["conv"])
    out = _run(c, "/packet Make the build faster", "/p/a")
    assert out["ok"] and out["go"] and out["href"].startswith("/p/a/compose?")
    text = urllib.parse.parse_qs(urllib.parse.urlparse(out["href"]).query)["instruction"][0]
    assert text.startswith("Make the build faster\n")
    assert "> Q: why is the build slow?" in text and "You asked" in text
    assert r["conv"] in text
    assert "Make the build faster" in c.get(out["href"]).text
    r = _run(c, "server question", "/")
    ag.wait(r["conv"])
    out = _run(c, "/packet", "/")
    assert out["href"].startswith("/new?objective=")
    assert "server question" in c.get(out["href"]).text


def test_one_console_id_per_page(tmp_path, fake):
    e, pkt = _new("a")
    c, ag = _agent_client(tmp_path, fake)
    ag.wait(_run(c, "hi", "/p/a/" + pkt.wpid)["conv"])     # the packet page lists it
    for url in ("/", "/p/a", "/p/a/" + pkt.wpid, "/p/a/console", "/console"):
        assert c.get(url).text.count('id="console"') == 1, url


def test_done_and_reopen(tmp_path, fake):
    e, pkt = _new("a")
    c = _client()
    r = _run(c, "/done shipped it", "/p/a")              # a project page: its root
    assert r["ok"], r
    meta = pkt.load_status()[0]
    assert meta["lifecycle"] == "done" and pkt.journal().records[-1]["note"] == "shipped it"
    assert _run(c, "/reopen @a")["ok"]
    assert pkt.load_status()[0]["lifecycle"] == "open"
    assert _run(c, "/drop", "/p/a/" + pkt.wpid)["ok"]
    assert pkt.load_status()[0]["lifecycle"] == "dropped"


# --- dash tasks from the console (docs/console-actions-plan.md) -----------------

def test_proposed_in_read_write():
    text = "/show\n/pause a1\n/resume a1\n/drop a1\n/answer @a1 q1=yes\n/open a1\n/ide a1"
    ro = console.proposed(text)
    assert [p["auto"] for p in ro] == [True, False, False, False, False, False, False]
    rw = console.proposed(text, rw=True, max_actions=1)
    # read-only ones run; one change runs, the next waits; the dangerous ones wait
    assert [p["auto"] for p in rw] == [True, True, False, False, False, True, False]


def test_read_write_switch_runs_proposals(tmp_path, fake):
    from work_packet.dash import agent
    e, pkt = _new("a")
    c, ag = _agent_client(tmp_path, fake)
    page = "/p/a/" + pkt.wpid
    r = _run(c, "/rw", page)
    assert r["ok"] and r["access"] == "rw" and "/drop" in r["text"]
    cid = r["conv"]
    assert ag.get(cid)["access"] == "rw"
    assert c.get("/console/conv?path=" + page).json()["conv"]["access"] == "rw"
    assert "Access now: read-write" in agent.primer(console.scope_of(page), console.Ctx(),
                                                     ag.get(cid))
    ag.wait(_run(c, "please propose something", page)["conv"])
    assert _state(pkt) == "PAUSED"                        # /pause ran without a click
    ran = [x for x in _events(ag, cid, "cmd") if x.get("auto")]
    assert [x["line"] for x in ran][:2] == ["/show", "/pause"]
    r = _run(c, "/ro", page)
    assert r["access"] == "ro" and ag.get(cid)["access"] == "ro"
    # /rw is the person's: the agent cannot propose it
    assert console.proposed("/rw\n/ro") == []


def test_read_write_needs_the_right(tmp_path, fake, monkeypatch):
    from work_packet.sched import authz
    _new("a")
    c, ag = _agent_client(tmp_path, fake)
    monkeypatch.setattr(authz, "check", lambda *a, **k: (_ for _ in ()).throw(
        authz.Denied("unix:eve may not agent-write here")))
    r = _run(c, "/rw", "/p/a")
    assert not r["ok"] and "may not agent-write" in r["text"]


def test_start_makes_a_packet_and_opens_it(tmp_path, fake):
    import os
    import time
    from work_packet import registry
    c, ag = _agent_client(tmp_path, fake)
    src = tmp_path / "deck.py"
    src.write_text("print('deck')\n")
    assert "folder" in _run(c, "/start")["text"]
    assert not _run(c, "/start nosuch name=x")["ok"]
    assert "--open" in _run(c, "/start folder name=x --open vim")["text"]
    r = _run(c, "/start folder name=s1 dir=%s copy=%s --open ide-web" % (tmp_path / "pk", src))
    assert r["ok"] and r["job"] and r["href"] == "/new/job/%s/log" % r["job"]
    assert any("copy %s" % src in ln["text"] for ln in r["lines"])
    for _ in range(100):
        done = [x for x in _events(ag, r["conv"], "cmd") if x.get("job")]
        if done:
            break
        time.sleep(0.05)
    out = done[0]["out"]
    assert out["ok"] and out["go"] and out["href"] == "/p/s1?open=ide-web", out
    assert registry.get("s1")
    assert os.path.isfile(tmp_path / "pk" / "s1" / "deck.py")
    # a refusal is at once, with nothing made
    r = _run(c, "/start folder name=s2 dir=%s copy=%s" % (tmp_path / "pk", tmp_path / "gone"))
    assert not r["ok"] and "no such file" in r["text"]
    # dir= is the parent: naming the packet's own folder would nest it
    r = _run(c, "/start folder name=s3 dir=%s" % (tmp_path / "pk" / "s3"))
    assert not r["ok"] and "folder=%s" % (tmp_path / "pk" / "s3") in r["text"]
    # nowhere to put it (no dir=, no board dir, no [packets] root): not the server's cwd
    r = _run(c, "/start folder name=s4")
    assert not r["ok"] and "no folder for it" in r["text"] and not registry.get("s4")


def test_the_persons_notes_are_in_the_primer(tmp_path, fake):
    import os
    from work_packet import registry
    from work_packet.dash import agent
    e, pkt = _new("a")
    c, ag = _agent_client(tmp_path, fake)
    h = os.environ["WPK_HOME"]
    page = "/p/a/" + pkt.wpid
    m = ag.get(_run(c, "/rw", page)["conv"])
    text = agent.primer(console.scope_of(page), console.Ctx(), m)
    assert "## The person's instructions" in text and "(none yet)" in text
    assert agent.notes_path(h) in text                    # where a new preference goes
    with open(agent.notes_path(h), "w") as fp:
        fp.write("Open VS Code at look size.\n")
    with open(registry.notes_path(None), "w") as fp:
        fp.write("Packets go in /packets/{{board}}/{{packet}}.\n")
    text = agent.primer(console.scope_of(page), console.Ctx(), m)
    assert "### For the console (%s)\n\nOpen VS Code at look size." % agent.notes_path(h) in text
    assert "Packets go in /packets/{{board}}/{{packet}}." in text
    assert "(none yet)" not in text


def test_ide_opens_the_packet_page(tmp_path, fake):
    e, pkt = _new("a")
    c, ag = _agent_client(tmp_path, fake)
    page = "/p/a/" + pkt.wpid
    r = _run(c, "/ide --size=look", page)
    assert r["ok"] and r["go"] and r["href"] == page + "?open=ide-web&size=look"
    assert _run(c, "/ide a --desktop")["href"] == "/p/a?open=ide-desktop"
    html = c.get(page + "?open=ide-web&size=look").text
    assert 'id="autoopen"' in html and 'name="size" value="look"' in html


def test_dash_tasks_as_commands(tmp_path, fake):
    from work_packet import inbox, registry
    e, pkt = _new("a")
    c = _client()
    page = "/p/a/" + pkt.wpid
    registry.new_board("tools")
    r = _run(c, "/board tools", page)
    assert r["ok"] and "moved a from main to tools" in r["text"]
    assert registry.get("a")["board"] == "tools"
    assert not _run(c, "/board nope", page)["ok"]
    r = _run(c, "/todo look at the deck later", page)
    assert r["ok"]
    got = [d for d in inbox.items(registry.home()) if d["text"] == "look at the deck later"]
    assert got and got[0]["project"] == "a" and got[0]["source"] == "console"
    assert _run(c, "/prio high", page)["ok"]
    assert "high" in str(registry.get("a"))
    assert not _run(c, "/prio sky-high", page)["ok"]
    assert _run(c, "/size none", page)["ok"]
    assert _run(c, "/next", page)["ok"]
    assert _run(c, "/hold @a for the demo", page)["ok"]
    assert _run(c, "/hold release", page)["ok"]
    r = _run(c, "/take", page)
    assert r["ok"] and _state(pkt) == "PAUSED"
    r = _run(c, "/close --delete", page)
    assert r["go"] and r["href"] == "/p/a/close?delete=1"
    assert registry.get("a")                              # nothing closed yet
    r = _run(c, "/close finished with it", page)
    assert r["ok"] and r["href"].startswith("/closed/"), r
    assert registry.get("a") is None


def test_only_the_owner_closes_or_goes_read_write(tmp_path, fake):
    _new("a")
    ctx = console.Ctx(owner=False)
    assert "owner" in console.run("/close @a", console.scope_of("/"), ctx)["text"]
    assert console.COMMANDS["close"].danger


# --- replies as Markdown, file paths as links (dash/replymd.py) ------------------

def test_reply_markdown_and_links(tmp_path):
    from work_packet.dash import replymd
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "plan.md").write_text("# Plan\n\nsee [x](x.md)\n")
    (tmp_path / "a.py").write_text("print(1)\n")
    meta = {"id": "c1", "cwd": str(tmp_path), "project_dir": None}
    text = ("**see** docs/plan.md and `a.py:3`, https://example.com/q).\n"
            "[the plan](docs/plan.md) <b>raw</b> /etc/passwd docs/gone.md\n"
            "/pause it\n"
            "- one")
    ev = {"k": "say", "id": "e", "text": text, "props": [{"at": 2, "i": 0, "line": "/pause it"}]}
    parts = replymd.wire(ev, meta)["parts"]
    assert [list(p) for p in parts] == [["html"], ["prop"], ["html"]]
    h = parts[0]["html"]
    href = replymd.file_href(meta, str(tmp_path / "docs" / "plan.md"))
    assert h.count('href="%s"' % href) == 2                   # in text, and the link's target
    assert 'href="%s"' % replymd.file_href(meta, str(tmp_path / "a.py")) in h
    assert "<code>a.py:3</code></a>" in h
    assert 'href="https://example.com/q"' in h and "<strong>" in h
    assert "&lt;b&gt;" in h and "/etc/passwd" in h and "passwd\"" not in h
    assert "docs/gone.md" in h and "gone.md\"" not in h      # not there: no link
    assert 'target="_blank"' in h
    assert "<li>one</li>" in parts[2]["html"]
    assert replymd.resolve(meta, "/etc/passwd") is None
    assert replymd.resolve(meta, "../" + tmp_path.name + "/a.py") == str(tmp_path / "a.py")


def test_reply_file_page(tmp_path, fake):
    import os
    from starlette.testclient import TestClient
    from work_packet.dash.agent import Agents
    from work_packet.dash.app import create_app
    ag = Agents(os.environ["WPK_HOME"])
    m = ag.new({"kind": "server", "project": None, "wpid": None}, str(tmp_path), "alice")
    (tmp_path / "n.md").write_text("# Notes\n\n[more](m.txt)\n")
    (tmp_path / "m.txt").write_text("plain\n")
    c = TestClient(create_app(agents=ag))
    url = "/console/c/%s/file?path=" % m["id"]
    r = c.get(url + str(tmp_path / "n.md"))
    assert r.status_code == 200 and "<h1>Notes</h1>" in r.text
    assert replymd_href(m, tmp_path / "m.txt") in r.text
    assert c.get(url + "m.txt").text == "plain\n"
    assert c.get(url + "/etc/passwd").status_code == 404
    assert c.get("/console/c/nope/file?path=m.txt").status_code == 404


def test_reply_links_into_any_project(tmp_path, fake):
    # A board-wide conversation names files in a project's folder, outside its cwd.
    import os
    from work_packet.dash import replymd
    e, pkt = _new("a")
    folder = replymd.roots({"cwd": str(tmp_path / "nowhere")})
    target = os.path.join(e["path"], "notes.md")
    with open(target, "w") as fp:
        fp.write("x\n")
    meta = {"id": "c1", "cwd": os.environ["WPK_HOME"], "project_dir": None}
    h = replymd.render("see `%s`, and %s" % (target, "/etc/hostname"), meta)
    assert h.count("/console/c/c1/file?path=") == 1 and "notes.md</code></a>" in h
    assert os.path.realpath(e["path"]) in folder


def replymd_href(m, p):
    from work_packet.dash import replymd
    return replymd.file_href(m, str(p)).replace("&", "&amp;")
