"""DFM events through the step's runner (docs/dfm-relay-plan.md): the runner's
sink and file, the channel to wpkd, and the spool when the channel is down."""

import asyncio
import json
import os
import socket
import threading
import time

import pytest

from test_dfm_events import SID, _plan, _send
from work_packet import dfmrelay, spool
from work_packet.dash import dfmrun, events

OTHER = SID[:-1] + "Z"
WPID = "01JB0000000000000000000000"


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("WPK_HOME", str(h))
    return str(h)


@pytest.fixture
def step_dir(tmp_path):
    d = tmp_path / "pkt" / "steps" / "0003"
    d.mkdir(parents=True)
    return str(d)


def _openssl():
    from work_packet.sched import ide_tls
    try:
        ide_tls.openssl()
    except RuntimeError:
        pytest.skip("no openssl")


def _relay(home, step_dir, env=None):
    env = {} if env is None else env
    r = dfmrelay.Relay(home, step_dir, WPID, 3, 1, 5, environ={"SLURM_JOB_ID": "77"})
    return r.start(env), env


def _lines(path):
    with open(path) as fp:
        return [json.loads(x) for x in fp]


def _wait(cond, s=10.0):
    end = time.time() + s
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


class Board:
    """wpkd's collector and channel on a loop of their own."""

    def __init__(self, home):
        from work_packet.dash.channel import Channel
        self.home = home
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        os.makedirs(events.journal_dir(home), exist_ok=True)
        self.coll = events.Collector(home)
        self.ch = self._run(Channel(home, self.coll).start())
        with open(os.path.join(home, "server.json"), "w") as fp:
            json.dump({"pid": os.getpid(), "host": socket.gethostname(),
                       "channel": self.ch.addr}, fp)

    def _run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(20)

    def stop(self):
        self._run(self.ch.stop())
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)


# --- the runner's sink ------------------------------------------------------------

def test_the_model_is_pointed_at_the_runner_not_at_wpkd(home, step_dir):
    env = {"DFM_EVENT_SINK": "file:/x.jsonl,unix:" + events.sock_path(home),
           "DFM_EVENT_CTX": "WPK_*"}
    r, env = _relay(home, step_dir, env)
    try:
        assert env["DFM_EVENT_SINK"] == "file:/x.jsonl,unix:" + r.sock_path
        assert env["DFM_EVENT_CTX"] == "WPK_*"
        assert oct(os.stat(r.dir).st_mode & 0o777) == "0o700"
    finally:
        r.stop()
    assert not os.path.exists(r.dir)


def test_the_runner_records_runs_and_marks_them(home, step_dir):
    r, _ = _relay(home, step_dir)
    _send(r.sock_path, _plan(), b"not json\n")               # a finished run, a junk line
    _send(r.sock_path, _plan(end=False, sid=OTHER))          # its producer went away
    held = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)  # still running at the end
    held.connect(r.sock_path)
    third = SID[:-2] + "YY"
    held.sendall(json.dumps(_plan(sid=third)[0]).encode() + b"\n")
    assert _wait(lambda: os.path.exists(r.path) and sum(
        1 for x in _lines(r.path) if x["sid"] == third) == 2)
    r.stop()
    held.close()
    got = _lines(r.path)
    first = [x for x in got if x["sid"] == SID]
    assert first[0]["ev"] == "conn.open" and first[0]["src"] == "wpk"
    assert first[0]["peer"] == os.getpid() and first[0]["job"] == "77" and first[0]["step"] == 3
    assert first[0]["host"] == socket.gethostname()
    assert [x["ev"] for x in first[1:]] == [x["ev"] for x in _plan()]    # no conn.close
    assert [x for x in got if x["sid"] == OTHER][-1] == {**[x for x in got if x["sid"] == OTHER][-1],
                                                         "ev": "conn.close", "why": "eof"}
    assert [x for x in got if x["sid"] == third][-1]["why"] == "step ended"


# --- no channel: the spool ----------------------------------------------------------

def test_with_no_wpkd_the_step_file_reaches_the_board_through_the_spool(home, step_dir):
    r, _ = _relay(home, step_dir)
    _send(r.sock_path, _plan())
    _send(r.sock_path, _plan(end=False, sid=OTHER))
    assert _wait(lambda: os.path.exists(r.path) and len(_lines(r.path)) == 16 + 14)
    t0 = time.time()
    r.stop()
    assert time.time() - t0 < 3                     # no channel: no waiting for one
    assert r.spooled
    assert spool.ingest(home) == 1
    v = dfmrun.view(dfmrun.load(home, SID))
    assert v["status"] == "fail" and v["peer"] == os.getpid()
    assert dfmrun.view(dfmrun.load(home, OTHER))["status"] == "lost"
    assert _lines(events.journal(home, SID)) == [x for x in _lines(r.path) if x["sid"] == SID]
    assert events.ingest_file(home, r.key, r.path) == 0       # had it all: nothing twice


def test_the_spool_reads_only_a_steps_event_file(home, tmp_path):
    spool.put("dfm", {"key": "k" * 12, "file": str(tmp_path / "secret.txt")}, home)
    assert spool.ingest(home) == 1                              # refused, logged
    assert not os.listdir(events.journal_dir(home)) if os.path.isdir(
        events.journal_dir(home)) else True


# --- the channel --------------------------------------------------------------------

def test_the_channel_carries_runs_while_the_step_runs(home, step_dir):
    _openssl()
    b = Board(home)
    try:
        r, _ = _relay(home, step_dir)
        _send(r.sock_path, _plan())
        # live: on the board before the step ends
        assert _wait(lambda: os.path.exists(events.journal(home, SID)) and
                     len(_lines(events.journal(home, SID))) == 16)
        r.stop()
        assert not r.spooled
        assert _lines(events.journal(home, SID)) == _lines(r.path)
        assert events.relay_offset(home, r.key) == os.path.getsize(r.path)
    finally:
        b.stop()


def test_a_restarted_wpkd_gets_the_rest_once(home, step_dir):
    _openssl()
    b = Board(home)
    r, _ = _relay(home, step_dir)
    try:
        _send(r.sock_path, _plan(end=False))
        assert _wait(lambda: os.path.exists(events.journal(home, SID)) and
                     len(_lines(events.journal(home, SID))) == 14)
        b.stop()
        _send(r.sock_path, _plan(sid=OTHER))                     # while wpkd is down
        assert _wait(lambda: sum(1 for x in _lines(r.path) if x["sid"] == OTHER) == 16)
        b = Board(home)                                          # back, on a new port
        assert _wait(lambda: os.path.exists(events.journal(home, OTHER)) and
                     len(_lines(events.journal(home, OTHER))) == 16, 20)
        r.stop()
        assert not r.spooled
        for sid in (SID, OTHER):
            assert _lines(events.journal(home, sid)) == [x for x in _lines(r.path)
                                                         if x["sid"] == sid]
    finally:
        b.stop()


def test_the_channel_refuses_a_client_it_does_not_know(home, step_dir):
    _openssl()
    from work_packet.dash import channel
    from work_packet.sched import ide_tls
    b = Board(home)
    try:
        d = channel.shared_dir(home)
        ide_tls.make_cert(os.path.join(d, "client.key"), os.path.join(d, "client.crt"), 1, "x")
        r, _ = _relay(home, step_dir)
        _send(r.sock_path, _plan())
        assert _wait(lambda: os.path.exists(r.path) and len(_lines(r.path)) == 16)
        r.stop()
        assert r.spooled and not os.path.exists(events.journal(home, SID))
    finally:
        b.stop()


# --- the collector ------------------------------------------------------------------

def test_the_collector_drops_a_resent_line(tmp_path):
    home = str(tmp_path)
    os.makedirs(events.journal_dir(home))
    rel = events.Relayed(events.Collector(home), "k" * 12)
    raw = [json.dumps(x).encode() + b"\n" for x in _plan()[:3]]
    for x in raw + raw[1:]:
        assert rel.feed(x)
    rel.save()
    rel.close("eof")
    assert [x["seq"] for x in _lines(events.journal(home, SID))] == [0, 1, 2]   # no wpk lines
    assert events.relay_offset(home, "k" * 12) == sum(map(len, raw + raw[1:]))


# --- in a step ----------------------------------------------------------------------

def test_a_step_relays_its_models_dfm_runs(tmp_path, fake, monkeypatch):
    from conftest import make_project
    from work_packet import executor
    proj, root = make_project(tmp_path)
    home = os.environ["WPK_HOME"]
    monkeypatch.setenv("DFM_EVENT_SINK", "unix:" + events.sock_path(home))   # wpkd's, inherited
    real, seen = executor.model.run, {}

    def spy(argv, *a, **kw):
        env = a[2]
        seen["sink"] = env["DFM_EVENT_SINK"]
        _send(env["DFM_EVENT_SINK"][len("unix:"):], _plan())    # a `dfm run` in the step
        return real(argv, *a, **kw)
    monkeypatch.setattr(executor.model, "run", spy)
    assert executor.step(proj).code == 0
    assert seen["sink"].startswith("unix:") and events.sock_path(home) not in seen["sink"]
    found = [os.path.join(dp, f) for dp, _, fs in os.walk(str(tmp_path)) for f in fs
             if f == dfmrelay.FILE]
    assert len(found) == 1 and "/steps/" in found[0], found
    assert [x["ev"] for x in _lines(found[0])][1:] == [x["ev"] for x in _plan()]
    assert spool.ingest(home) == 1                      # no wpkd: the spool has it
    assert dfmrun.view(dfmrun.load(home, SID))["status"] == "fail"
