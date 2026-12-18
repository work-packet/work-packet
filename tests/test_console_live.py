"""The console agent with the real ``claude -p`` (sonnet), read-write: the request
that started docs/console-actions-plan.md. By hand only:

    WPK_LIVE=1 pytest tests/test_console_live.py -s

Each run costs a few tens of cents. Nothing here runs in CI.
"""

import os
import time

import pytest

from work_packet import project, registry

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("WPK_LIVE") != "1", reason="set WPK_LIVE=1"),
]

ASK = ("Create a new packet on the psstools board named pss-in-ai-age. Copy relevant "
       "collateral (eg build script, notes) from pssc-debug. Open vscode for me to work "
       "on the slides")


def _transcript(ag, cid):
    for ev in ag.transcript(cid):
        k = ev["k"]
        if k == "say":
            print("SAY:", ev["text"])
        elif k == "tool":
            print("TOOL:", ev["name"], ev.get("what", ""))
        elif k == "cmd":
            o = ev.get("out") or {}
            print("CMD%s: %s -> %s %s" % (" (auto)" if ev.get("auto") else
                                         " (job)" if ev.get("job") else "",
                                         ev["line"], o.get("text"), o.get("href") or ""))
        elif k == "end":
            print("END:", ev.get("ok"), "$%.3f" % (ev.get("cost") or 0), ev.get("error") or "")


def test_make_a_packet_from_the_console(tmp_path, monkeypatch):
    from work_packet.dash import console, newjobs
    from work_packet.dash.agent import Agents
    home = str(tmp_path / "home")
    monkeypatch.setenv("WPK_HOME", home)
    os.makedirs(home)
    monkeypatch.chdir(tmp_path)
    boards = tmp_path / "packets"
    registry.new_board("psstools")
    # pssc-debug: a packet on psstools with a deck build script and notes in its folder
    src = boards / "psstools" / "pssc-debug"
    (src / "docs" / "design").mkdir(parents=True)
    (src / "docs" / "design" / "pss-and-ai-deck-build.py").write_text(
        "# builds the PSS-and-AI slide deck\nprint('deck')\n")
    (src / "docs" / "design" / "pss-and-ai-notes.md").write_text(
        "# Talk notes\n\n- PSS as the spec an AI agent works from\n")
    (src / "src").mkdir()
    (src / "src" / "pssc.c").write_text("int main(void) { return 0; }\n")
    project.new("pssc-debug", None, path=str(src), packet=True)
    registry.move("pssc-debug", "psstools")
    with open(os.path.join(home, "config.toml"), "a") as fp:
        fp.write('[packets]\nroot = "%s"\n' % boards)

    ag = Agents(home)
    ctx = console.Ctx(home, by="tester", principal="unix:%s" % os.environ.get("USER", "x"),
                      agents=ag, jobs=newjobs.CreateJobs(home))
    sc = console.scope_of("/b/psstools")
    assert console.line("/rw", sc, ctx)["access"] == "rw"
    r = console.line(ASK, sc, ctx)
    cid = r["conv"]
    ag.wait(cid, timeout=300)
    for _ in range(200):                  # a /start's job reports after the reply
        if not any(e["k"] == "cmd" and e["line"].startswith("/start") and not e.get("job")
                   for e in ag.transcript(cid)) or \
                any(e.get("job") for e in ag.transcript(cid)):
            break
        time.sleep(0.1)
    _transcript(ag, cid)
    e = registry.get("pss-in-ai-age")
    assert e is not None, "no packet made"
    assert e.get("board") == "psstools"
    made = os.path.dirname(e["path"]) if e["path"].endswith(".wpk") else e["path"]
    print("MADE:", made, sorted(os.listdir(made)))
    assert any("deck-build" in n for n in os.listdir(made)) or \
        os.path.isfile(os.path.join(made, "docs", "design", "pss-and-ai-deck-build.py"))


def test_asks_before_it_makes_one(tmp_path, monkeypatch):
    """A request that wants a check first: the agent asks with /ask, nothing is made
    until the answer, and then the packet goes in the board's folder."""
    from work_packet.dash import console, newjobs
    from work_packet.dash.agent import Agents
    home = str(tmp_path / "home")
    monkeypatch.setenv("WPK_HOME", home)
    os.makedirs(home)
    monkeypatch.chdir(tmp_path)
    boards = tmp_path / "packets"
    registry.new_board("verilator")
    with open(os.path.join(home, "config.toml"), "a") as fp:
        fp.write('[packets]\nroot = "%s"\n' % boards)
    ag = Agents(home)
    ctx = console.Ctx(home, by="tester", principal="unix:%s" % os.environ.get("USER", "x"),
                      agents=ag, jobs=newjobs.CreateJobs(home))
    sc = console.scope_of("/b/verilator")
    assert console.line("/rw", sc, ctx)["access"] == "rw"
    cid = console.line("Set up an empty packet on the verilator board for notes on "
                       "randomization coverage, called rand-coverage-notes. Check the plan "
                       "with me before you make it.", sc, ctx)["conv"]
    ag.wait(cid, timeout=300)
    _transcript(ag, cid)
    asked = [e for e in ag.transcript(cid) if e["k"] == "cmd" and (e.get("out") or {})
             .get("cmd") == "ask"]
    assert asked, "it did not /ask"
    assert registry.get("rand-coverage-notes") is None, "made before the answer"
    choice = (asked[-1]["out"].get("choices") or ["yes"])[0]
    print("ANSWER:", choice)
    console.line(choice, sc, ctx)
    ag.wait(cid, timeout=300)
    for _ in range(200):
        if registry.get("rand-coverage-notes"):
            break
        time.sleep(0.1)
    _transcript(ag, cid)
    e = registry.get("rand-coverage-notes")
    assert e is not None, "not made after the answer"
    assert str(boards / "verilator" / "rand-coverage-notes") in e["path"]
