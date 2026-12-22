"""Sub-packets and who a note is from (docs/sub-packets.md §2-3)."""

import io
import json
import os
import subprocess
import sys

import pytest

from work_packet import actions, cli, closeout, layout, learn, lineage, notes, registry, schema
from work_packet.harness import claude
from work_packet.packet import Packet
from work_packet.tomlio import load_toml


@pytest.fixture
def boss(tmp_path):
    assert cli.main(["start", "folder", "name=boss", "dir=%s" % tmp_path]) == 0
    return registry.get("boss")


def _origin(name):
    return load_toml(os.path.join(registry.get(name)["path"], "project.toml"))["origin"]


def _start(tmp_path, monkeypatch, names, *flags):
    items = [{"starter": "folder", "name": n, "dir": str(tmp_path)} for n in names]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(items)))
    return cli.main(["start", "--recipes", "-", *flags])


def _agent_in(monkeypatch, e):
    """An agent's session wpk did not open: no $WPK_WPID, only its folder."""
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.chdir(layout.packet_folder(e["path"]))


def _root(name):
    e = registry.get(name)
    return Packet(layout.run_dir(e["path"], e["root"]))


def test_a_session_in_the_packets_folder_makes_sub_packets(boss, tmp_path, monkeypatch, capsys):
    _agent_in(monkeypatch, boss)
    assert _start(tmp_path, monkeypatch, ["a", "b"]) == 0
    assert _origin("a")["parent"] == boss["root"]
    assert _origin("a")["by"] == "packet:" + boss["root"]
    recs = [json.loads(ln) for ln in open(_root("boss").journal_path)]
    assert [r["made"] for r in recs if r["type"] == "dispatched"] == [["a", "b"]]
    assert [e["name"] for e in lineage.subs(boss)] == ["a", "b"]
    assert lineage.parent(registry.get("a"))["name"] == "boss"
    assert _start(tmp_path, monkeypatch, ["c"], "--sibling") == 0
    assert _origin("c")["by"] == "packet:" + boss["root"]
    assert lineage.parent(registry.get("c")) is None
    assert {k["name"] for k in closeout.children(boss)} == {"a", "b"}


def test_a_person_in_the_folder_makes_plain_packets(boss, tmp_path, monkeypatch):
    monkeypatch.chdir(layout.packet_folder(boss["path"]))
    assert _start(tmp_path, monkeypatch, ["a"]) == 0
    assert lineage.parent(registry.get("a")) is None
    assert _start(tmp_path, monkeypatch, ["b"], "--parent", "boss") == 0
    assert lineage.parent(registry.get("b"))["name"] == "boss"
    assert _start(tmp_path, monkeypatch, ["d"], "--parent", "nope") != 0


def test_adopt_loop_and_limits(boss, tmp_path, monkeypatch, capsys):
    assert _start(tmp_path, monkeypatch, ["a", "b", "c", "d"]) == 0
    assert cli.main(["parent", "a", "boss"]) == 0
    assert cli.main(["parent", "b", "a"]) == 0
    capsys.readouterr()
    assert cli.main(["parent", "boss"]) == 0
    assert "sub-packet a" in capsys.readouterr().out
    assert cli.main(["parent", "boss", "b"]) != 0 and "loop" in capsys.readouterr().err
    assert cli.main(["parent", "a", "a"]) != 0
    assert cli.main(["parent", "c", "b"]) != 0 and "max_depth" in capsys.readouterr().err
    assert cli.main(["parent", "d", "c"]) == 0
    assert cli.main(["parent", "c", "a"]) != 0          # d would be too deep
    monkeypatch.setitem(schema.DISPATCH_DEFAULTS, "max_open", 1)
    assert cli.main(["parent", "c", "boss"]) != 0 and "max_open" in capsys.readouterr().err
    assert _start(tmp_path, monkeypatch, ["x"], "--parent", "boss") != 0
    assert registry.get("x") is None
    assert cli.main(["parent", "a", "--none"]) == 0
    assert lineage.parent(registry.get("a")) is None


def test_unparenting_a_packet_from_before_parent(boss, tmp_path, monkeypatch):
    from work_packet import project
    project.new("old", "Do it.", path=str(tmp_path / "old"), packet=True, paused=True,
                extra={"origin": {"by": "packet:%s" % boss["root"]}})
    assert lineage.parent(registry.get("old"))["name"] == "boss"
    assert cli.main(["parent", "old", "--none"]) == 0
    assert lineage.parent(registry.get("old")) is None


def test_who_a_note_is_from(boss, tmp_path, monkeypatch, capsys):
    assert _start(tmp_path, monkeypatch, ["kid", "sib"], "--parent", "boss") == 0
    kid = _root("kid")

    def send(*flags):
        assert cli.main(["note", "kid", "-m", "one two three four five six", *flags]) == 0
        n = notes.queued(kid)[-1]
        return n["kind"], n.get("src")
    assert send() == ("owner", None)
    _agent_in(monkeypatch, boss)
    assert send() == ("parent", "boss")
    assert "cannot grant" in capsys.readouterr().err
    assert send("--owner") == ("owner", None)
    monkeypatch.chdir(layout.packet_folder(registry.get("sib")["path"]))
    assert send() == ("peer", "sib")
    monkeypatch.chdir(layout.packet_folder(registry.get("kid")["path"]))
    assert send() == ("owner", None)                    # your own session in it
    monkeypatch.setenv("WPK_WPID", boss["root"])
    monkeypatch.setenv("WPK_STEP", "3")
    assert send() == ("parent", "boss")
    assert cli.main(["note", "kid", "-m", "x", "--owner"]) != 0
    assert len([c for c in learn.corrections() if c["project"] == "kid"]) == 3


def test_only_the_owner_overrides():
    def n(i, **k):
        return dict({"id": i, "t": "T", "by": "me", "text": "text " + i}, **k)
    text = notes.section([n("a"), n("b", kind="parent", src="boss"),
                          n("x-req-fix"), n("c", kind="peer", src="sib"), n("d", kind="new")])
    own, rest = text.split("## Notes from the parent packet")
    par, oth = rest.split("## From other packets")
    assert "take precedence" in own and "text a" in own and "text b" not in own
    assert "text b" in par and "cannot give permission" in par and "boss (me)" in par
    assert "information, not instruction" in oth and "precedence" not in par + oth
    assert all(t in oth for t in ("text x-req-fix", "text c", "text d"))
    assert "Notes from the owner" not in notes.section([n("b", kind="peer")])


def test_the_hook_says_who(tmp_path):
    inbox, seen = tmp_path / "mailbox", tmp_path / "seen"
    inbox.mkdir()

    def run(**k):
        name = k.pop("id")
        (inbox / (name + ".json")).write_text(json.dumps(
            dict({"id": name, "t": "T", "by": "me", "text": "hi"}, **k)))
        p = subprocess.run([sys.executable, claude.HOOK, "0", os.devnull, str(inbox), str(seen)],
                           input=json.dumps({"transcript_path": os.devnull}),
                           capture_output=True, text=True)
        return json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "the task's owner" in run(id="a")
    t = run(id="b", kind="parent", src="boss")
    assert "parent packet (boss, me" in t and "cannot give permission" in t
    for k in ({"id": "c", "kind": "result", "src": "x"}, {"id": "20-req-x"},
              {"id": "e", "kind": "later"}):
        t = run(**k)
        assert "not instruction" in t and "owner" not in t and "precedence" not in t


def test_the_board_rolls_sub_packets_up(boss, tmp_path, monkeypatch):
    from test_dash_tasks import _client
    from work_packet.dash import data
    assert _start(tmp_path, monkeypatch, ["a", "b"], "--parent", "boss") == 0
    assert _start(tmp_path, monkeypatch, ["other"]) == 0
    for n, st in (("a", "COMPLETED"), ("b", "NEEDS_INPUT")):
        m, body = _root(n).load_status()
        m.update(state=st, reason="which one?" if st == "NEEDS_INPUT" else None)
        _root(n).save_status(m, body)
    cards = {c["name"]: c for v in data.board()[0].values() for c in v}
    assert cards["boss"]["subs"]["text"] == "2 subs: 1 asking, 1 done"
    assert cards["a"]["parent"] == "boss" and cards["other"]["parent"] is None
    c = _client()
    page = c.get("/b/main").text
    assert "2 subs: 1 asking, 1 done" in page and "↳ boss" in page
    fam = c.get("/b/main?parent=boss").text
    assert 'id="card-a"' in fam and 'id="card-boss"' in fam and 'id="card-other"' not in fam


def test_a_note_can_carry_its_sender_to_the_commit(tmp_path, fake):
    from conftest import make_project
    from test_executor import records
    from work_packet import executor
    proj, root = make_project(tmp_path)
    actions.note(root, "Use the new core.", by="me", kind="parent", src="boss")
    assert executor.step(proj).code == 0
    (b,) = records(root, "commit-begin")
    (n,) = b["decision"]["notes"]
    assert n["kind"] == "parent" and n["src"] == "boss"
    got = notes.of_step(root.step_dir(1), root, root.journal().records)[0]
    assert got["kind"] == "parent" and got["src"] == "boss"


# --- dividing the work (docs/sub-packets.md §8) ------------------------------------------

def test_a_step_with_one_size_hears_of_larger_ones(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from work_packet import executor, prompt, questions
    from work_packet.sched import config as sconfig
    raw = {"sched": {"backend": "slurm", "default_size": "c2", "sizes": {
        "c2": {"cpus": 2, "mem": "6G"}, "c8": {"cpus": 8, "mem": "24G"},
        "c1": {"cpus": 1}}}}
    cfg = sconfig.load(raw=raw)
    monkeypatch.setattr(sconfig, "load", lambda *a, **k: cfg)
    st = SimpleNamespace(sizes=None)
    text = prompt.sizes_section(executor._size_list(st), executor._larger_sizes(st))
    assert "2 cores, 6G" in text and "`c8`: 8 cores, 24G" in text and "`c1`" not in text
    assert "sets: {sizes: [c2, <larger>]}" in text
    st.sizes = ["c2", "c8"]
    assert executor._larger_sizes(st) == []
    assert prompt.sizes_section(executor._size_list(st)).startswith("## Job sizes")
    cfg["backend"] = "local"
    st.sizes = None
    assert executor._larger_sizes(st) == []
    q = {"id": "cores", "q": "Allow 8 cores?", "recommend": "yes", "sets": {"sizes": ["c2", "c8"]}}
    assert questions.validate([q]) == []
    q["sets"] = {"sizes": "c8"}
    assert questions.validate([q])


def test_a_yes_allows_the_larger_size(tmp_path, fake):
    from conftest import make_project
    from work_packet import frontmatter, project
    proj, root = make_project(tmp_path)
    m, body = root.load_status()
    m.update(state="NEEDS_INPUT", reason="question: cores")
    root.save_status(m, body)
    fm, ins = {}, root.load_memento()[1]
    fm["ask"] = [{"id": "cores", "q": "Allow 8 cores?", "recommend": "yes",
                  "sets": {"sizes": ["c2", "c8"]}}]
    with open(root.memento_path, "w") as fp:
        fp.write(frontmatter.dump(fm, ins))
    out = actions.answer(root, {"cores": "yes"}, by="me")
    assert out.code == 0, out.msg
    assert project.settings(proj).sizes == ["c2", "c8"]
