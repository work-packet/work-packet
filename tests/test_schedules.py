"""Schedules: a command or a step every so often, and telling you of new output
(schedules.py, docs/schedules.md)."""

import os
import re
import sys
import time

import pytest

from test_sched_dispatch import home, new, wait   # noqa: F401 - a fixture

from work_packet import (clock, executor, longjobs, notify, project, registry, schedules, scheduler,
                         schema, statusline, views)
from work_packet.cli import main
from work_packet.sched import config as sconfig
from work_packet.sched.backends.local import Local

LA = "America/Los_Angeles"
MON = "2026-12-28T05:41:00Z"        # a Monday


def utc(s):
    return schema.parse_timestamp(s)


# --- recurrence -----------------------------------------------------------------------------------

@pytest.mark.parametrize("every,after,due", [
    ("monday 05:41", "2026-12-25T12:00:00Z", MON),
    ("Mon 05:41", MON, "2027-01-04T05:41:00Z"),                 # later than, not at
    ("mon, thu 05:41", MON, "2026-12-31T05:41:00Z"),
    ("daily 07:00", "2026-12-25T06:59:59Z", "2026-12-25T07:00:00Z"),
    ("weekday 08:30", "2026-12-25T09:00:00Z", "2026-12-28T08:30:00Z"),
    ("month", "2026-12-25T00:00:00Z", "2027-01-01T09:00:00Z"),
    ("month 31 06:00", "2027-02-01T00:00:00Z", "2027-02-28T06:00:00Z"),
    ("4h", "2026-12-25T01:00:00Z", "2026-12-25T05:00:00Z"),
    ("2 days", "2026-12-25T01:00:00Z", "2026-12-27T01:00:00Z"),
])
def test_next_due(every, after, due):
    assert clock.next_due(every, utc(after), "UTC") == utc(due)


def test_an_interval_counts_from_its_anchor():
    got = clock.next_due("4h", utc("2026-12-25T09:30:00Z"), "UTC", anchor=utc("2026-12-25T01:00:00Z"))
    assert got == utc("2026-12-25T13:00:00Z")


@pytest.mark.parametrize("every,after,due", [
    ("sunday 02:30", "2027-03-08T00:00:00Z", "2027-03-14T10:30:00Z"),   # skipped: 03:30 PDT
    ("sunday 01:30", "2026-10-26T12:00:00Z", "2026-11-01T08:30:00Z"),   # twice: the first, PDT
    ("sunday 01:30", "2026-11-01T08:30:00Z", "2026-11-08T09:30:00Z"),   # and only once, then PST
    ("daily 07:00", "2027-03-13T16:00:00Z", "2027-03-14T14:00:00Z"),    # the wall time stays
    ("1 day", "2027-03-13T16:00:00Z", "2027-03-14T15:00:00Z"),
])
def test_clock_changes(every, after, due):
    assert clock.next_due(every, utc(after), LA) == utc(due)


@pytest.mark.parametrize("bad", ["", None, "monday 25:00", "someday 05:41", "1m", "0h", "month 32",
                                 "monday 05:41 extra", "05:41", "month 1 2"])
def test_a_bad_recurrence_says_what_to_write(bad):
    with pytest.raises(clock.ResumeError, match="monday 05:41|too often"):
        clock.parse_every(bad)


# --- running --------------------------------------------------------------------------------------

@pytest.fixture
def proj(home, monkeypatch):                                        # noqa: F811
    monkeypatch.setenv("WPK_NOW", "2026-12-25T12:00:00Z")
    plan, pkt = new("p")
    project.change_settings(plan.path, lambda d: [d.update(tz="UTC") or "tz"], "test")
    state(pkt, "COMPLETED", lifecycle="open")
    return plan.path, pkt


def state(pkt, st, **kw):
    meta, body = pkt.load_status()
    meta.update(state=st, reason=None, wake_at=None)
    meta.update(kw)
    pkt.save_status(meta, body)


def at(monkeypatch, t):
    monkeypatch.setenv("WPK_NOW", t)


def add(p, name="collect", every="monday 05:41", cmd=("true",), **kw):
    d = dict(name=name, every=every, **kw)
    if "step" not in kw:
        d["command"] = list(cmd)
    return schedules.add(p, d, by="me")


def st(p, name="collect"):
    return schedules._state(p, name)


def finish(p, pkt, name="collect"):
    """Run the long jobs until the schedule's run has ended, then record it."""
    b, cfg = Local(), sconfig.load()

    def over():
        longjobs.run(None, b, cfg)
        return not longjobs.live()
    assert wait(over)
    schedules.sync()
    return schedules.runs(p, name)[0]


def test_a_command_runs_on_two_dates_with_no_step(proj, monkeypatch):
    p, pkt = proj
    add(p, cmd=["sh", "-c", "echo $WPK_SCHEDULE $WPK_SCHEDULE_DUE"])
    schedules.sync()
    assert st(p)["next"] == MON and "run" not in st(p)
    for n, day in enumerate((MON, "2027-01-04T05:41:00Z"), 1):
        at(monkeypatch, day)
        schedules.sync()
        assert st(p)["run"]["state"] == "running"
        r = finish(p, pkt)
        assert (r["n"], r["state"], r["exit"], r["due"], r["late_s"]) == (n, "ok", 0, day, 0)
        assert r["host"] and r["tail"] == "collect %s" % day
    assert st(p)["next"] == "2027-01-11T05:41:00Z"
    meta = pkt.load_status()[0]
    assert meta["state"] == "COMPLETED" and meta["step"] == 0
    # The packet is left alone: no prompt tells of the runs, and none keeps it from finishing.
    assert longjobs.section(pkt, 1) == "" and longjobs.unfinished(pkt) == []


def test_wpk_tick_runs_it(proj, monkeypatch, capsys):
    p, pkt = proj
    add(p)
    at(monkeypatch, MON)
    assert main(["tick"]) == 0

    def recorded():
        main(["tick"])
        return schedules.runs(p, "collect")
    assert wait(recorded) and schedules.runs(p, "collect")[0]["state"] == "ok"
    assert scheduler.next_wake(registry.entries()) == utc("2027-01-04T05:41:00Z")


def test_a_failed_run_is_told_once_and_the_next_one_runs(proj, monkeypatch):
    p, pkt = proj
    add(p, cmd=["sh", "-c", "echo no login; test -e ok"], cwd=".")
    keys = set()
    for n, day in enumerate((MON, "2027-01-04T05:41:00Z"), 1):
        at(monkeypatch, day)
        schedules.sync()
        assert finish(p, pkt)["state"] == "failed"
        (it,) = schedules.items(p)
        assert it["failed"] and "exit 1: no login" in it["text"]
        keys.add((it["source"], it["since"]))
    assert len(keys) == 1 and "failed 2 times" in it["text"]
    open(os.path.join(schedules.folder(p, {}), "ok"), "w").close()
    at(monkeypatch, "2027-01-11T05:41:00Z")
    schedules.sync()
    assert finish(p, pkt)["state"] == "ok" and schedules.items(p) == []


def test_a_command_that_cannot_start_is_a_failed_run(proj, monkeypatch):
    p, pkt = proj
    add(p)
    monkeypatch.setattr(longjobs, "submit", lambda *a, **kw: (_ for _ in ()).throw(
        longjobs.LongJobError("no size 'gone'")))
    at(monkeypatch, MON)
    schedules.sync()
    assert "no size 'gone'" in schedules.items(p)[0]["text"]
    assert st(p)["next"] == "2027-01-04T05:41:00Z"


def test_missed_runs_catch_up_once(proj, monkeypatch):
    p, pkt = proj
    add(p)
    at(monkeypatch, "2027-01-12T00:00:00Z")          # three Mondays later
    schedules.sync()
    r = finish(p, pkt)
    assert (r["due"], r["missed"]) == (MON, 2) and r["late_s"] > 14 * 86400
    assert len(schedules.runs(p, "collect")) == 1 and st(p)["next"] == "2027-01-18T05:41:00Z"


def test_runs_never_overlap(proj, monkeypatch):
    p, pkt = proj
    add(p, every="1h", cmd=["sleep", "60"])
    at(monkeypatch, "2026-12-25T13:00:00Z")
    schedules.sync()
    job = st(p)["run"]["job"]
    longjobs.run(None, Local(), sconfig.load())
    for t in ("2026-12-25T14:00:00Z", "2026-12-25T16:30:00Z"):
        at(monkeypatch, t)
        schedules.sync()
    assert st(p)["run"]["job"] == job and st(p)["run"]["skipped"] == 3
    assert len(longjobs.of_packet(pkt)) == 1
    with pytest.raises(schedules.ScheduleError, match="never overlap"):
        schedules.ask(p, "collect")
    with pytest.raises(schedules.ScheduleError, match="under way"):
        schedules.remove(p, "collect")
    longjobs.cancel(longjobs.find(pkt, job))
    assert finish(p, pkt)["state"] == "cancelled" and schedules.items(p) == []
    assert st(p)["next"] == "2026-12-25T17:00:00Z"


def test_paused_then_resumed_catches_nothing_up(proj, monkeypatch):
    p, pkt = proj
    add(p)
    assert schedules.pause(p, "collect") and not schedules.pause(p, "collect")
    at(monkeypatch, "2027-01-05T00:00:00Z")
    schedules.sync()
    assert "next" not in st(p) and schedules.rows(p)[0]["status"] == "paused"
    schedules.pause(p, "collect", False)
    schedules.sync()
    assert st(p)["next"] == "2027-01-11T05:41:00Z" and not schedules.runs(p, "collect")


def test_a_crash_while_starting_does_not_run_it_twice(proj, monkeypatch):
    p, pkt = proj
    add(p)
    at(monkeypatch, MON)
    real = schedules._put
    calls = []

    def put(*a):
        calls.append(a)
        if len(calls) == 2:
            raise OSError("disk full")
        real(*a)
    monkeypatch.setattr(schedules, "_put", put)
    schedules.sync()                                    # submitted, and that was not recorded
    monkeypatch.setattr(schedules, "_put", real)
    assert st(p)["run"]["state"] == "held" and len(longjobs.of_packet(pkt)) == 1
    schedules.sync()
    assert st(p)["run"]["state"] == "running" and len(longjobs.of_packet(pkt)) == 1


def test_the_packet_stays_usable_and_done_stops_it(proj, monkeypatch):
    p, pkt = proj
    add(p)
    for s, kw in (("PAUSED", {"reason": "by hand"}), ("PAUSED", {"reason": "claimed"}),
                  ("SLEEPING", {"wake_at": "2999-01-01T00:00:00Z"})):
        state(pkt, s, **kw)
        schedules.ask(p, "collect", "me")
        schedules.sync()
        assert finish(p, pkt)["state"] == "ok" and pkt.load_status()[0]["state"] == s
    out = executor.mark(pkt, "done", by="me")
    assert out.code == 0 and "its schedule stops: collect" in out.msg
    at(monkeypatch, "2027-01-05T00:00:00Z")
    schedules.sync()
    assert "next" not in st(p) and schedules.rows(p)[0]["status"] == "stopped"
    with pytest.raises(schedules.ScheduleError, match="done"):
        schedules.ask(p, "collect")
    assert "its schedule goes on: collect" in executor.mark(pkt, "reopen", by="me").msg
    schedules.sync()
    assert st(p)["next"] == "2027-01-11T05:41:00Z"


# --- steps ----------------------------------------------------------------------------------------

def test_a_step_hands_the_packet_a_task_when_it_is_free(proj, monkeypatch):
    p, pkt = proj
    add(p, "report", "month", step="Write the monthly report")
    state(pkt, "NEEDS_INPUT", reason="which one?")
    at(monkeypatch, "2027-01-01T09:00:00Z")
    schedules.sync()
    assert "your answer" in st(p, "report")["run"]["why"]
    assert schedules.rows(p)[0]["status"] == "held"
    at(monkeypatch, "2027-02-02T00:00:00Z")             # another due time passes: one run, still
    schedules.sync()
    state(pkt, "COMPLETED")
    schedules.sync()
    run = st(p, "report")["run"]
    assert run["state"] == "running" and run["skipped"] == 1 and "why" not in run
    assert pkt.load_status()[0]["state"] == "RUNNABLE"
    text = open(pkt.memento_path).read()
    assert "due 2027-01-01 09:00 UTC, 31 days late; 1 other due time passed" in text
    assert "Write the monthly report" in text and "resume: done" in text
    schedules.sync()                                     # its own work does not hold or repeat it
    assert len([r for r in pkt.journal().records if r["type"] == "handoff"]) == 1
    state(pkt, "COMPLETED", stopped="2027-02-02T00:00:00Z")
    schedules.sync()
    assert schedules.runs(p, "report")[0]["state"] == "ok"
    (it,) = schedules.items(p)                           # its report is news, told once
    assert not it["failed"] and not executor.unread(pkt.load_status()[0])


@pytest.mark.parametrize("st_,kw,why", [
    ("PAUSED", {"reason": "by hand"}, "paused"), ("PAUSED", {"reason": "setup"}, "not been started"),
    ("RUNNABLE", {}, "busy"), ("FAILED", {"reason": "x"}, "failed at other work"),
    ("COMPLETED", {"autonomy": "manual"}, "yours alone")])
def test_what_holds_a_step(proj, monkeypatch, st_, kw, why):
    p, pkt = proj
    add(p, "report", "month", step="Go")
    state(pkt, st_, **kw)
    at(monkeypatch, "2027-01-01T09:00:00Z")
    schedules.sync()
    assert why in st(p, "report")["run"]["why"] and pkt.load_status()[0]["state"] == st_
    if st_ != "RUNNABLE":                                # asked for by you, it goes
        schedules.ask(p, "report", "me")
        schedules.sync()
        assert pkt.load_status()[0]["state"] == "RUNNABLE"


def test_a_failed_step_does_not_hold_the_next(proj, monkeypatch):
    p, pkt = proj
    add(p, "report", "month", step="Go")
    for n, t in enumerate(("2027-01-01T09:00:00Z", "2027-02-01T09:00:00Z"), 1):
        at(monkeypatch, t)
        schedules.sync()
        assert st(p, "report")["run"]["n"] == n and st(p, "report")["run"]["state"] == "running"
        state(pkt, "FAILED", reason="3 attempts failed")
        schedules.sync()
        assert schedules.runs(p, "report")[0]["state"] == "failed"
    assert schedules.items(p) == []                      # the packet's own failure says it


# --- telling --------------------------------------------------------------------------------------

def ask(p, pkt, name="collect"):
    schedules.ask(p, name, "me")
    schedules.sync()
    return finish(p, pkt, name)


def test_new_output_is_news_and_a_run_is_not(proj, monkeypatch):
    p, pkt = proj
    top = schedules.folder(p, {})
    os.makedirs(os.path.join(top, "data"))
    open(os.path.join(top, "data", "old.json"), "w").write("{}")
    add(p, cmd=["sh -c 'test ! -e go || cat go > data/$(cat go).json'"], output=["data/*.json"])
    r = ask(p, pkt)
    assert r["state"] == "ok" and r["text"] == "nothing new" and schedules.items(p) == []
    sinces = []
    for i, f in enumerate(("one", "two")):
        at(monkeypatch, "2026-12-25T1%d:00:00Z" % (3 + i))
        open(os.path.join(top, "go"), "w").write(f)
        assert ask(p, pkt)["files"] == ["data/%s.json" % f]
        (it,) = schedules.items(p)
        sinces.append(it["since"])
    assert sinces[1] > sinces[0]                          # so a snooze or a push is of this one
    assert "2 runs with new output; the last: 1 new or changed file: data/two.json" in it["text"]
    assert schedules.mark_seen(p, "collect") and schedules.items(p) == []
    assert schedules.runs(p, "collect")[0]["news"]        # it stays on the record


def test_what_a_command_says_is_news_unless_quiet(proj):
    p, pkt = proj
    say = [sys.executable + " -m work_packet job signal '12 repos lost traffic'"]
    add(p, cmd=say)
    add(p, "hush", cmd=say, notify="quiet")
    add(p, "plain", cmd=["echo", "169 repos"])
    for n in ("collect", "hush", "plain"):
        ask(p, pkt, n)
    assert [i["text"] for i in schedules.items(p)] == ["collect: 12 repos lost traffic"]
    assert schedules.runs(p, "hush")[0]["said"] == ["12 repos lost traffic"]


def test_push_digest_and_browser(proj, tmp_path):
    from work_packet.dash import data
    p, pkt = proj
    bad = ["false"]
    say = [sys.executable + " -m work_packet job signal hello"]
    for n, c, k in (("loud", say, "push"), ("loud-bad", bad, "push"), ("soft", say, "board"),
                    ("soft-bad", bad, "board")):
        add(p, n, cmd=c, notify=k)
        ask(p, pkt, n)
    cols, _ = data.board()
    its = {i["text"].split()[0].strip(":"): i for i in notify.items(cols)}
    assert {k: v["type"] for k, v in its.items()} == {
        "loud": "output", "loud-bad": "failure", "soft": "output", "soft-bad": "failure"}
    assert its["loud"]["url"] == "/p/p/schedules/loud"
    cfg = notify.config({"ntfy_url": "https://x/y", "digest": "hourly"})
    assert [notify.pushable(its[k], cfg, time.time(), browser=True) for k in sorted(its)] == [
        True, True, False, False]
    sent = []
    out = notify.tick(str(tmp_path / "h"), cols, cfg, send=lambda c, t, b, **kw: sent.append((t, b)))
    assert len(out["pushed"]) == 2 and out["digest"] == 2
    assert ("p: new output", "loud: hello") in sent
    notify.tick(str(tmp_path / "h"), cols, cfg, send=lambda c, t, b, **kw: sent.append((t, b)))
    assert len(sent) == 3                                 # each once


# --- showing it -----------------------------------------------------------------------------------

def test_it_reads_as_scheduled(proj, capsys):
    from work_packet.dash import data
    p, pkt = proj
    add(p)
    for s, kw in (("COMPLETED", {}), ("PAUSED", {"reason": "by hand"}),
                  ("PAUSED", {"reason": "created with --paused"})):
        state(pkt, s, **kw)
        meta = pkt.load_status()[0]
        b = views.ball(meta, scheds=schedules.armed(p, meta))
        assert b["who"] == "scheduled" and "collect runs Mon 2026-12-28 05:41" in b["text"]
        assert views.column(meta, scheds=schedules.armed(p, meta)) == "Waiting"
    # Finished with no `lifecycle` counts as done, but not while its schedule goes on.
    state(pkt, "COMPLETED", lifecycle=None)
    out = "\n".join(views.ps(registry.entries()))
    assert "scheduled:scheduled" in out and "SLEEPING" not in out
    assert re.search(r"  collect +- +Scheduled +0 +2026-12-28 05:41 \(in .*every monday 05:41; never run", out)
    assert data.board()[0]["Waiting"][0]["name"] == "p"
    assert "collect runs" in statusline.describe(p)


def test_the_card_follows_the_schedule(proj):
    from work_packet.dash import data
    p, pkt = proj
    add(p, cmd=["false"])

    def texts():
        ov = [c for v in data.board()[0].values() for c in v][0]
        return [i["text"] for i in ov["sched_items"]]
    assert texts() == []
    ask(p, pkt)
    assert texts() == ["collect failed: exit 1"]
    schedules.mark_seen(p, "collect")
    assert texts() == []


def test_overdue_says_so(proj, monkeypatch):
    p, pkt = proj
    add(p)
    at(monkeypatch, "2026-12-28T07:00:00Z")
    assert "is wpkd running?" in schedules.brief(schedules.armed(p))
    assert "Is `wpk serve` running?" in "\n".join(schedules.lines(p))


# --- the command line and the board ---------------------------------------------------------------

def test_cli(proj, monkeypatch, capsys):
    p, pkt = proj

    def run(*a):
        code = main(["schedule", *a, "--packet", "p"] if "--" not in a else
                    ["schedule", *a[:a.index("--")], "--packet", "p", *a[a.index("--"):]])
        return code, "".join(capsys.readouterr())
    code, out = run("add", "collect", "--every", "monday 05:41", "--output", "data/*.json", "--", "echo",
                    "--size", "a b")
    assert code == 0 and "next Mon 2026-12-28 05:41" in out
    assert schedules.get(p, "collect")["command"] == ["echo", "--size", "a b"]
    assert "already" in run("add", "collect", "--every", "4h", "--", "x")[1]
    assert run("add", "collect", "--every", "4h", "--replace", "--", "echo", "hi")[0] == 0
    assert st(p)["next"] == "2026-12-25T16:00:00Z"
    code, out = run("add", "bad", "--every", "never", "--", "x")
    assert code == 4 and "monday 05:41" in out
    assert run("add", "bad", "--every", "month")[0] == 4                       # neither
    assert "for commands" in run("add", "bad", "--every", "month", "--step", "Go", "--size", "x")[1]
    assert "no size" in run("add", "bad", "--every", "month", "--size", "zz", "--", "x")[1]
    assert "stay inside" in run("add", "bad", "--every", "month", "--output", "../x", "--", "x")[1]
    assert "next pass" in run("run", "collect")[1]
    schedules.sync()
    finish(p, pkt)
    code, out = run("show", "collect")
    assert "ok Fri 2026-12-25" in out and "The end of run 1's output:\nhi" in out
    assert "Scheduled  every 4h" in run("list")[1]
    assert run("pause", "collect")[0] == 0 and "Paused" in run()[1]
    monkeypatch.setenv("WPK_STEP", "3")
    assert run("resume", "collect")[0] == 2 and run("list")[0] == 0             # the owner's
    monkeypatch.delenv("WPK_STEP")
    assert run("rm", "collect")[0] == 0 and "no schedules" in run("list")[1]
    assert len(schedules.runs(p, "collect")) == 1


def test_a_broken_file_is_said_and_stops_nothing_else(proj, capsys):
    p, pkt = proj
    with open(os.path.join(p, "schedules.toml"), "w") as fp:
        fp.write('[[schedule]]\nname = "x"\nevery = "whenever"\ncommand = ["true"]\n')
    assert schedules.sync() == [] and schedules.next_due(p) is None
    assert "cannot read the recurrence" in schedules.items(p)[0]["text"]
    assert "cannot read" in "\n".join(views.ps(registry.entries(), show_all=True))


def test_the_page(proj):
    from starlette.testclient import TestClient
    from work_packet.dash.app import create_app
    p, pkt = proj
    top = schedules.folder(p, {})
    add(p, cmd=["echo '# Hi' > out.md; echo done"], output=["*.md"])
    open(os.path.join(top, "secret.txt"), "w").write("no")
    ask(p, pkt)
    c = TestClient(create_app())
    assert "NEW OUTPUT" in c.get("/").text
    page = c.get("/p/p").text
    assert 'id="schedules"' in page and "SCHEDULED" in page and "Run now" in page
    page = c.get("/p/p/schedules/collect").text
    assert "every monday 05:41" in page and "out.md" in page and ">NEW<" in page and "done" in page
    assert schedules.items(p) == []                                   # opening it is seeing it
    assert "Hi" in c.get("/p/p/schedules/collect/file?path=out.md").text
    assert c.get("/p/p/schedules/collect/file?path=secret.txt").status_code == 404
    assert c.get("/p/p/schedules/none").status_code == 404
    c.post("/p/p/schedules/collect", data={"op": "pause"})
    assert schedules.rows(p)[0]["status"] == "paused"
    c.post("/p/p/schedules/collect", data={"op": "resume"})
    c.post("/p/p/schedules/collect", data={"op": "run"})
    assert schedules.rows(p)[0]["status"] == "scheduled" and st(p)["asked"]
