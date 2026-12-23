"""Long jobs: a step starts one, the packet sleeps, its end or a signal wakes it (longjobs.py)."""

import json
import os
import signal
import threading
import time
from datetime import timedelta

import pytest

from test_sched_dispatch import home, new, wait, write_config   # noqa: F401 - a fixture

from work_packet import (clock, executor, frontmatter, longjobs, project, questions, registry, scheduler, schema,
                         views, waiting)
from work_packet.cli import main
from work_packet.sched import config as sconfig
from work_packet.sched.backends import Task, unknown
from work_packet.sched.backends.local import Local
from work_packet.sched.backends.slurm import Slurm
from work_packet.sched.dispatcher import Dispatcher


@pytest.fixture
def pkt(home):                                                      # noqa: F811
    return new("p")[1]


def sub(pkt, *cmd, t=60, **kw):
    return longjobs.submit(pkt, list(cmd) or ["true"], t, **kw)


def go(pkt, backend, name, until=longjobs.ENDED):
    assert wait(lambda: longjobs.run(None, backend, sconfig.load()) is not None and
                longjobs.find(pkt, name)["state"] == until), longjobs.find(pkt, name)
    return longjobs.find(pkt, name)


def later(monkeypatch, **kw):
    monkeypatch.setenv("WPK_NOW", schema.format_timestamp(clock.now() + timedelta(**kw)))


def sleep_on(pkt, *targets, mode="all"):
    meta, body = pkt.load_status()
    on = [x for t in targets for x in longjobs.resolve(pkt, t)[0]]
    meta.update(state="SLEEPING", reason=None, wake_at="2999-01-01T00:00:00Z", waiting_on=on, wait_mode=mode,
                resume_expr="wait " + ", ".join(t.replace(":", " ") for t in targets))
    pkt.save_status(meta, body)


def awake(pkt):
    return bool(scheduler.due(registry.entries()))


def test_it_runs_with_the_steps_environment_but_not_its_secrets_or_number(pkt, monkeypatch, tmp_path):
    for k, v in (("MY_VAR", "x y"), ("MY_API_KEY", "s3cret"), ("GH_TOKEN", "s3cret"), ("WPK_STEP", "7")):
        monkeypatch.setenv(k, v)
    r = sub(pkt, "env; pwd; echo oops >&2; exit 3", name="e")
    d = longjobs._dir(r)
    assert r["state"] == "QUEUED" and r["step"] == 7
    assert os.stat(os.path.join(d, "env.json")).st_mode & 0o777 == 0o600
    assert "s3cret" not in open(os.path.join(d, "env.json")).read()
    for k in ("MY_API_KEY", "GH_TOKEN", "WPK_STEP"):
        monkeypatch.delenv(k)
    monkeypatch.setenv("PATH", os.environ["PATH"] + ":/node/bin")
    r = go(pkt, Local(), "e")
    log = open(os.path.join(d, "log")).read()
    assert (r["how"], r["code"]) == ("exited", 3) and r["host"]
    assert "MY_VAR=x y\n" in log and "oops" in log and ":/node/bin\n" in log and "%s\n" % tmp_path in log and "WPK_CPUS=1\n" in log
    assert "WPK_STEP=0\n" in log                    # an agent's still, but not killed with step 7
    assert not os.path.exists(os.path.join(d, "env.json"))
    assert longjobs.live() == [] and "FAILED (exit 3)" in longjobs.state_text(r)


def test_time_limit_cancel_and_a_command_that_is_not_there(pkt, monkeypatch):
    b = Local()
    r = sub(pkt, "sleep", "60", name="slow", t=1)
    assert go(pkt, b, "slow")["how"] == "timeout"
    r = sub(pkt, "sleep", "60", name="stop")
    go(pkt, b, "stop", longjobs.RUNNING)
    assert longjobs.cancel(r) and go(pkt, b, "stop")["how"] == "cancelled"
    r = sub(pkt, "sleep", "60", name="never")
    longjobs.cancel(r)
    assert go(pkt, b, "never")["how"] == "cancelled" and "started" not in longjobs.find(pkt, "never")
    sub(pkt, "/no/such", "thing", name="none")
    r = go(pkt, b, "none")
    assert r["code"] == 127 and "No such file" in longjobs.tail(r, 5)


def test_what_may_be_asked_for(pkt, monkeypatch):
    def no(match, *a, **kw):
        with pytest.raises(longjobs.LongJobError, match=match):
            sub(pkt, *a, **kw)
    no("--time is required", t=None)
    no("no size", size="huge")
    no("lower-case", name="Big One")
    no(r"24 h each.*job_hours: 25", t=25 * 3600 - 5)
    no(r"16 in all.*job_cores: 17", cpus=17)
    q = [{"id": "q", "q": "?", "sets": {"job_hours": 48, "job_cores": 32}}]
    assert not questions.validate(q) and questions.validate([dict(q[0], sets={"job_hours": 0})])
    project.set_values(longjobs_proj(pkt), [("job_hours", "48"), ("job_cores", "32")], "test")
    assert sub(pkt, t=48 * 3600, cpus=32, name="big")["cpus"] == 32
    no("has not ended", name="big")
    assert [sub(pkt, "./run.sh", "x")["name"] for _ in range(2)] == ["run-sh", "run-sh-2"]


def longjobs_proj(pkt):
    return project.project_of(pkt.path)


def test_the_projects_other_jobs_hold_its_cores(pkt, fakelocal):
    for n in ("a", "b"):
        sub(pkt, name=n, cpus=10)
    longjobs.run(None, fakelocal, sconfig.load())
    a, b = longjobs.of_packet(pkt)
    assert (a["state"], b["state"]) == ("PENDING", "QUEUED") and "10 of its 16" in b["why"]
    fakelocal.lose(a["ref"], "node failure")
    longjobs.run(None, fakelocal, sconfig.load())
    assert longjobs.find(pkt, "a")["state"] == "PENDING"            # its result may only be late


def test_gone_without_a_result(pkt, fakelocal, monkeypatch):
    r = sub(pkt, name="a")
    longjobs.run(None, fakelocal, sconfig.load())
    ref = longjobs.find(pkt, "a")["ref"]
    fakelocal.poll = lambda refs: {ref: unknown()}
    longjobs.run(None, fakelocal, sconfig.load())
    assert "gone" not in longjobs.find(pkt, "a")                    # not listed yet
    later(monkeypatch, minutes=3)
    longjobs.run(None, fakelocal, sconfig.load())
    with open(os.path.join(longjobs._dir(r), "launch.log"), "w") as fp:
        fp.write("x\nwpk: command not found\n")            # it never got as far as the wrapper
    later(monkeypatch, minutes=2)
    longjobs.run(None, fakelocal, sconfig.load(), poll=False)
    assert longjobs.find(pkt, "a")["state"] == "PENDING"
    longjobs.run(None, fakelocal, sconfig.load())
    r = longjobs.find(pkt, "a")
    assert r["how"] == "lost" and "batch system; command not found" in longjobs.state_text(r)


def test_it_runs_once_however_often_it_is_submitted(pkt, tmp_path):
    r = sub(pkt, "echo x >> %s/n" % tmp_path, name="a")
    d = longjobs._dir(r)
    assert (longjobs.execute(d), longjobs.execute(d)) == (0, 0)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    assert open(str(tmp_path / "n")).read() == "x\n"
    assert go(pkt, Local(), "a")["code"] == 0                       # wpkd was away: the file says


def test_a_submit_that_fails_is_tried_again_then_told(pkt, fakelocal):
    from work_packet.sched.backends import BackendError

    def down(task):
        raise BackendError("sbatch: down")
    fakelocal.submit = down
    sub(pkt, name="a")
    longjobs.run(None, fakelocal, sconfig.load())
    assert longjobs.find(pkt, "a")["state"] == "QUEUED"
    for _ in range(4):
        longjobs.run(None, fakelocal, sconfig.load())
    assert "NOT STARTED: could not submit: sbatch: down" in longjobs.state_text(longjobs.find(pkt, "a"))


def test_waiting(pkt, fakelocal):
    p = clock.parse_resume
    assert p("wait job a, job b started, at most in 6 hours").targets == ("job:a", "job:b:started")
    assert p("wait any jobs").targets == ("jobs",) and p("wait any jobs").mode == "any"
    with pytest.raises(clock.ResumeError):
        p("wait job a finished")
    assert "no such job (known: none)" in longjobs.resolve(pkt, "job:a")[1]
    assert "no job" in waiting.resolve(pkt, {}, ["jobs"], [], None)[1]
    a, b = sub(pkt, name="a"), sub(pkt, name="b")
    assert waiting.resolve(pkt, {}, ["jobs"], [], None)[0] == ["job:" + a["id"], "job:" + b["id"]]
    sleep_on(pkt, "job:a", "job:b")
    assert not [x for x in schema.validate_status(pkt.load_status()[0]) if x.level == "error"]
    assert views.ball(pkt.load_status()[0])["text"] == "waiting on job a, job b"
    assert not awake(pkt)
    longjobs.execute(longjobs._dir(a))
    longjobs.run(None, fakelocal, sconfig.load())
    assert not awake(pkt)                                           # all of them
    sleep_on(pkt, "job:a", "job:b", mode="any")
    assert awake(pkt)
    sleep_on(pkt, "job:b:started")
    assert not awake(pkt)
    with open(os.path.join(longjobs._dir(b), "started.json"), "w") as fp:
        json.dump({"t": "2026-01-01T00:00:00Z", "host": "n1", "ref": None}, fp)
    longjobs.run(None, fakelocal, sconfig.load())
    assert awake(pkt)


def test_a_signal_wakes_it_once(pkt, fakelocal):
    a = sub(pkt, name="a")
    sub(pkt, name="b")
    longjobs.run(None, fakelocal, sconfig.load())
    longjobs.section(pkt, 1)
    sleep_on(pkt, "job:a", "job:b")
    with pytest.raises(longjobs.LongJobError):
        longjobs.say("x", {})
    longjobs.say("ten  seeds\nfailed", {"WPK_JOB_DIR": longjobs._dir(a)})
    longjobs.run(None, fakelocal, sconfig.load(), poll=False)
    assert awake(pkt)
    assert "it said" in longjobs.section(pkt, 2) and not awake(pkt)
    assert "ten seeds failed" in longjobs.section(pkt, 2)           # the step's next attempt
    assert "ten seeds" not in longjobs.section(pkt, 3)


def test_the_prompt_tells_an_end_once(pkt):
    sub(pkt, "for i in $(seq 99); do echo line $i; done; exit 1", name="a")
    go(pkt, Local(), "a")
    s = longjobs.section(pkt, 4)
    assert "**a**: FAILED (exit 1)" in s and "line 99" in s and "line 60\n" in s and "line 59\n" not in s
    assert longjobs.section(pkt, 4) == s and longjobs.section(pkt, 5) == ""


def test_a_frozen_tree_starts_nothing_and_a_dropped_packet_stops_its_job(pkt, fakelocal, monkeypatch):
    from work_packet import ptree
    sub(pkt, name="a")
    monkeypatch.setattr(ptree, "held", lambda e, h=None: {"name": "top"})
    longjobs.run(None, fakelocal, sconfig.load())
    assert longjobs.find(pkt, "a")["why"] == "top is on hold or frozen" and not fakelocal.jobs
    monkeypatch.setattr(ptree, "held", lambda e, h=None: None)
    longjobs.run(None, fakelocal, sconfig.load())
    assert executor.mark(pkt, "drop", "me").code == 0
    longjobs.run(None, fakelocal, sconfig.load())
    assert fakelocal.cancelled
    longjobs.run(None, fakelocal, sconfig.load())
    assert longjobs.find(pkt, "a")["how"] == "cancelled"


def test_a_packet_with_a_job_running_is_not_done(pkt):
    sub(pkt, name="a")
    os.makedirs(os.path.join(pkt.pending_dir, "state"), exist_ok=True)
    with open(os.path.join(pkt.pending_dir, "memento.md"), "w") as fp:
        fp.write(frontmatter.dump({"resume": "done"}, ""))
    with open(os.path.join(pkt.pending_dir, "summary.md"), "w") as fp:
        fp.write("Done.\n")
    assert "these jobs have not ended: a" in executor._validate_pending(pkt)[1]


def test_what_slurm_is_given(pkt):
    r = sub(pkt, name="regress", cpus=8, mem="16G", t=3600)
    seen = []

    class S(Slurm):
        def submit(self, task):
            seen.append(self.submit_argv(task))
            return "41"
    longjobs.run(None, S(dict(sconfig.load(), node_env="export A=1")), sconfig.load(), poll=False)
    v = seen[0]
    assert v[v.index("-c") + 1] == "8" and v[v.index("--mem") + 1] == "16384M" and v[v.index("-t") + 1] == "1:05:00"
    assert v[v.index("-J") + 1].startswith("wpkjob:")               # adopt() must not take it for a step
    assert v[-1] == "export A=1 && exec python3 -m work_packet job exec " + longjobs._dir(r)
    assert isinstance(Task, type)


@pytest.mark.parametrize("how", ["dispatcher", "killed"])
def test_through_real_steps(pkt, fake, monkeypatch, tmp_path, how):
    """Submit in a step, sleep, and run again when it ends; the step's end leaves it be."""
    fake("longjob")
    monkeypatch.delenv("WPK_NOW")
    monkeypatch.setenv("FAKE_JOB", "while [ ! -e %s/go ]; do sleep 0.1; done; echo all passed" % tmp_path)
    stop, poke = threading.Event(), threading.Event()
    t = threading.Thread(target=Dispatcher().run, args=(stop, poke), kwargs={"max_wait": 1})
    t.start()
    try:
        assert wait(lambda: pkt.load_status()[0]["state"] == "SLEEPING")
        assert wait(lambda: (longjobs.find(pkt, "regress") or {}).get("state") == "RUNNING")
        if how == "killed":                 # wpkd stops without waiting for the job; a new one takes over
            stop.set()
            poke.set()
            t.join(10)
            assert not t.is_alive()
            stop.clear()
            t = threading.Thread(target=Dispatcher().run, args=(stop, poke), kwargs={"max_wait": 1})
            t.start()
        time.sleep(1)
        assert pkt.load_status()[0]["step"] == 1
        (tmp_path / "go").write_text("")
        assert wait(lambda: pkt.load_status()[0]["state"] == "COMPLETED"), pkt.load_status()
    finally:
        (tmp_path / "go").write_text("")
        stop.set()
        poke.set()
        t.join(10)
    got = open(os.path.join(pkt.step_dir(2), "prompt.md")).read()
    assert "**regress**: passed (exit 0)" in got and "all passed" in got


def test_the_command_and_the_page(pkt, capsys, monkeypatch):
    import re
    from starlette.testclient import TestClient
    from work_packet.dash.app import create_app
    assert main(["job", "submit", "--packet", "p", "--wait", "0", "--time", "2h", "--name", "a", "--",
                 "echo", "a b"]) == 0
    assert "resume: wait job a" in capsys.readouterr().out
    assert main(["job", "submit", "--packet", "p", "--", "true"]) != 0
    assert main(["job", "ls", "--packet", "p"]) == 0 and "echo 'a b'" in capsys.readouterr().out
    c = TestClient(create_app())
    page = c.get("/p/p/%s" % pkt.wpid).text
    assert "Cancel job" in page and "waiting to start" in page
    csrf = re.search(r'name="csrf" value="([^"]*)"', page).group(1)
    c.post("/p/p/%s/act" % pkt.wpid, data={"csrf": csrf, "action": "cancel-job", "job": "a"},
           headers={"origin": "http://testserver"})
    assert go(pkt, Local(), "a")["how"] == "cancelled"
    assert main(["job", "status", "a", "--packet", "p"]) == 0 and "cancelled" in capsys.readouterr().out
    assert write_config
