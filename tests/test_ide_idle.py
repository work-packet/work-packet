"""An idle IDE gives its slot back (docs/ide-idle-plan.md)."""

import json
import os
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from starlette.testclient import TestClient  # noqa: E402

from test_sched_ide import Pool, backends, config, get_until_up, home, kinds  # noqa: E402,F401
from work_packet import schema  # noqa: E402
from work_packet.sched import ide, ide_job, jobs  # noqa: E402

KEY = "0123456789ab"


# --- the node: work in its terminals --------------------------------------------------

def fake_proc(d, procs):
    """``procs``: ``{pid: (ppid, tty, comm, ticks)}`` as /proc/<pid>/stat."""
    for pid, (ppid, tty, comm, ticks) in procs.items():
        os.makedirs(os.path.join(d, str(pid)), exist_ok=True)
        f = ["S", ppid, 0, 0, tty, 0, 0, 0, 0, 0, 0, ticks, 0, 0, 0, 20, 0]
        with open(os.path.join(d, str(pid), "stat"), "w") as fp:
            fp.write("%d (%s) %s\n" % (pid, comm, " ".join(str(x) for x in f)))


TREE = {100: (1, 0, "code-server", 50),          # the server
        101: (100, 0, "node", 900),              # its extension host
        102: (101, 34816, "bash", 5),            # a terminal
        103: (102, 34816, "verilator sim", 7),   # what you ran in it
        104: (101, 0, "claude", 11),             # an agent the extension started
        105: (104, 0, "rg", 3),                  # what the agent runs
        106: (101, 0, "pylance", 400),           # an extension's helper: not work
        200: (1, 34816, "bash", 99)}             # not under the server


def test_work_is_terminals_and_agents(tmp_path):
    fake_proc(str(tmp_path), TREE)
    assert ide_job.tree_work(100, str(tmp_path)) == {102: 5, 103: 7, 104: 11, 105: 3}


def test_the_node_writes_when_its_terminals_work(tmp_path):
    proc, d = str(tmp_path / "proc"), tmp_path / "srv"
    d.mkdir()
    fake_proc(proc, TREE)

    class Server:
        pid, done = 100, False

        def poll(self):
            return 0 if self.done else None
    s = Server()
    ide_job.watch_work(str(d), s, every=0.1, proc=proc)

    def read():
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                return json.loads((d / "work").read_text())
            except (OSError, ValueError):
                time.sleep(0.02)
        raise AssertionError("no work file")
    time.sleep(0.35)
    assert read()["busy_at"] is None                  # helpers only: idle
    fake_proc(proc, {103: (102, 34816, "verilator sim", 500)})     # the sim runs
    deadline = time.time() + 5
    while read()["busy_at"] is None and time.time() < deadline:
        time.sleep(0.05)
    w = read()
    assert w["busy_at"] is not None and w["procs"] == 4
    s.done = True


# --- the board: the rules ---------------------------------------------------------------

class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def job_backend(h, clock):
    from work_packet.dash.ide import JobBackend
    be = JobBackend(h, dict(schema.IDE_DEFAULTS), KEY, clock=clock)
    be.closed_s = 600
    be.proc = "job"
    be.last = clock()
    return be


def test_no_tab_stops_after_closed(tmp_path):
    c = Clock()
    be = job_backend(str(tmp_path), c)
    c.t += 599
    assert be.idle_due() is None
    c.t += 2
    assert "no tab open" in be.idle_due() and "10 min" in be.idle_due()


def test_work_in_a_terminal_keeps_it_with_no_tab(tmp_path):
    c = Clock()
    be = job_backend(str(tmp_path), c)
    os.makedirs(be.dir, exist_ok=True)
    c.t += 590
    now = time.time()
    with open(os.path.join(be.dir, "work"), "w") as fp:
        json.dump({"t": now, "busy_at": now - 10, "cpu_s": 9, "procs": 2}, fp)
    be._read_work()
    c.t += 500
    assert be.idle_due() is None
    with open(os.path.join(be.dir, "work"), "w") as fp:     # stale: the job is gone
        json.dump({"t": now - 600, "busy_at": now - 600}, fp)
    be._read_work()
    c.t += 500
    assert be.idle_due() is not None


def test_a_beating_tab_keeps_it_with_no_input(tmp_path):
    c = Clock()
    be = job_backend(str(tmp_path), c)
    be.clients = 1
    for _ in range(8 * 60):                          # 8 h, no input, a beat a minute
        c.t += 60
        be.beat()
        assert be.idle_due() is None


def test_a_tab_that_stops_beating_stops_it(tmp_path):
    c = Clock()
    be = job_backend(str(tmp_path), c)
    be.clients = 1                                    # asleep: its socket still looks open
    be.beat()
    c.t += 599
    assert be.idle_due() is None
    c.t += 2
    assert "no tab open" in be.idle_due()


def test_a_beat_with_no_socket_keeps_it(tmp_path):
    c = Clock()
    be = job_backend(str(tmp_path), c)               # the board restarted: VS Code reconnecting
    for _ in range(20):
        c.t += 60
        be.beat()
    assert be.idle_due() is None


def test_a_tab_without_the_beat_counts_as_in_use(tmp_path):
    c = Clock()
    be = job_backend(str(tmp_path), c)
    be.clients = 1                                    # a page loaded before the beat
    c.t += 4 * 3600
    assert be.idle_due() is None


# --- end to end: stopped stays stopped --------------------------------------------------

def wait_no_jobs(h, timeout=30):
    deadline = time.time() + timeout
    while jobs.all(h) and time.time() < deadline:
        time.sleep(0.1)
    assert jobs.all(h) == []


def test_a_stopped_ide_starts_again_only_when_you_ask(home, tmp_path):
    from work_packet.dash.app import create_app
    config(home, jobs=2)
    pool = Pool(home)
    try:
        bs = backends(home, tmp_path, poke=pool.poke.set)
        key = bs.register("/x", size="look")
        with TestClient(create_app(home, ide_backend=bs),
                        base_url="http://127.0.0.1:7878") as c:
            r, _ = get_until_up(c, "/ide/%s/" % key)
            assert "/static/ide_idle.js" in r.text
            assert c.get("/static/ide_idle.js").status_code == 200
            beat = c.post("/ide/%s/__wpk/active" % key)
            assert beat.status_code == 204 and bs.get(key).beat_at is not None
            # Idle: stopped, and why.
            bs.get(key)._stop_now("idle: no tab open and no work in its terminals for 5 min")
            pool.poke.set()
            wait_no_jobs(home)
            assert "idle" in ide.stopped(key, home)["why"]
            # A tab's reload or reconnect does not start it.
            r = c.get("/ide/%s/" % key)
            assert r.status_code == 503 and "VS Code was stopped" in r.text and "idle" in r.text
            with pytest.raises(Exception):
                with c.websocket_connect("ws://127.0.0.1:7878/ide/%s/x" % key,
                                         headers={"origin": "http://127.0.0.1:7878"}) as ws:
                    ws.receive_text()
            time.sleep(0.5)
            assert ide.requests(home) == [] and jobs.all(home) == []
            # The button does.
            r = c.post("/ide/%s/__wpk/start" % key, data={"back": "/ide/%s/" % key},
                       headers={"origin": "http://127.0.0.1:7878"}, follow_redirects=False)
            assert r.status_code == 303
            get_until_up(c, "/ide/%s/" % key)
            assert ide.stopped(key, home) is None and kinds(home) == ["ide"]
            # Cancelled outside the board (scancel, run_limit): stopped too.
            from work_packet.sched import control
            control.cancel_jobs(lambda r: r.kind == "ide", "test", "out of time", h=home,
                                lost=False)
            pool.poke.set()
            wait_no_jobs(home)
            assert ide.stopped(key, home)["why"] == "out of time"
            assert c.get("/ide/%s/" % key).status_code == 503
            # A link you clicked (or a reload you made) starts it.
            deadline = time.time() + 30
            while time.time() < deadline:
                r = c.get("/ide/%s/" % key, headers={"sec-fetch-user": "?1"})
                if r.status_code == 200:
                    break
                time.sleep(0.2)
            assert r.status_code == 200
    finally:
        pool.close()


def test_another_size_restarts_the_job(home, tmp_path):
    from work_packet.dash.app import create_app
    from work_packet.sched import events
    config(home, jobs=4, sizes={"big": {"cpus": 2}})
    pool = Pool(home)
    try:
        bs = backends(home, tmp_path, poke=pool.poke.set)
        key = bs.register("/x", size="look")
        with TestClient(create_app(home, ide_backend=bs),
                        base_url="http://127.0.0.1:7878") as c:
            get_until_up(c, "/ide/%s/" % key)
            first = jobs.all(home)[0]
            assert first.size == "look"
            bs.register("/x")                       # the menu's "same size"
            bs.register("/x", size="look")
            assert [(r.id, r.cancel) for r in jobs.all(home)] == [(first.id, None)]
            bs.register("/x", size="big")
            assert jobs.all(home)[0].cancel and ide.get(key, home)["replaces"] == first.id
            assert "restarting" in bs.get(key).state()
            pool.poke.set()
            deadline = time.time() + 30
            while time.time() < deadline:
                recs = jobs.all(home)
                if [r.size for r in recs] == ["big"] and ide.endpoint(key, home):
                    break
                time.sleep(0.1)
            assert [r.size for r in jobs.all(home)] == ["big"]
            get_until_up(c, "/ide/%s/" % key)
            assert ide.stopped(key, home) is None
            why = [e["why"] for e in events.read(home) if e["type"] == "cancelled"]
            assert why == ["restarted as big (was look)"]
            bs.register("/x")                       # same size: big stays
            assert [(r.size, r.cancel) for r in jobs.all(home)] == [("big", None)]
    finally:
        pool.close()


def test_stop_on_the_pool_page(home, tmp_path):
    from work_packet.dash.app import create_app
    config(home, jobs=2)
    pool = Pool(home)
    try:
        bs = backends(home, tmp_path, poke=pool.poke.set)
        key = bs.register("/x", size="look")
        with TestClient(create_app(home, ide_backend=bs),
                        base_url="http://127.0.0.1:7878") as c:
            get_until_up(c, "/ide/%s/" % key)
            page = c.get("/sched").text
            assert "/sched/ide/%s/stop" % key in page and "<code>/x</code>" in page
            form = page.split("/sched/ide/%s/stop" % key)[1].split("</form>")[0]
            assert 'name="csrf"' in form            # the guard refuses it without one
            r = c.post("/sched/ide/%s/stop" % key, headers={"origin": "http://127.0.0.1:7878"},
                       follow_redirects=False)
            assert r.status_code == 303
            pool.poke.set()
            wait_no_jobs(home)
            assert "pool page" in ide.stopped(key, home)["why"]
            assert c.post("/sched/ide/..%2f..%2fx/stop").status_code == 404
    finally:
        pool.close()


def test_closed_is_a_duration():
    assert schema.validate_sched({"backend": "slurm", "ide": {"closed": "90s"}}) == []
    bad = schema.validate_sched({"backend": "slurm", "ide": {"closed": "soon"}})
    assert bad and "sched.ide.closed" in str(bad)
    assert schema.validate_sched({"backend": "slurm", "ide": {"idle": "30m"}})     # gone
