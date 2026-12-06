"""Shared state over NFS (docs/it-bringup-plan.md Phase 3): locks that hold
across threads as well as hosts, and SQLite databases kept off NFS."""

import os
import threading
import time

import pytest

from work_packet import fsutil, history, index, ledger, registry, schema


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("WPK_HOME", str(h))
    return str(h)


def _config(home, text):
    with open(os.path.join(home, "config.toml"), "w") as fp:
        fp.write(text)


# --- FileLock --------------------------------------------------------------------

def test_a_file_lock_excludes_another_thread(tmp_path):
    # On NFS flock is a POSIX lock, which another thread of the process gets at
    # once; the thread lock in FileLock is what keeps them apart.
    p = str(tmp_path / "x.lock")
    order = []
    with fsutil.FileLock(p):
        t = threading.Thread(target=lambda: (fsutil.FileLock(p).close(), order.append("t")))
        t.start()
        time.sleep(0.2)
        order.append("main")
    t.join(5)
    assert order == ["main", "t"]


def test_a_held_file_lock_refuses_a_non_blocking_take(tmp_path):
    p = str(tmp_path / "x.lock")
    lk = fsutil.FileLock(p)
    with pytest.raises(BlockingIOError):
        fsutil.FileLock(p, blocking=False)
    lk.close()
    lk.close()                                      # a second close is harmless
    fsutil.FileLock(p, blocking=False).close()


def test_on_network_fs_reads_mountinfo(tmp_path):
    mi = tmp_path / "mountinfo"
    mi.write_text("22 1 8:2 / / rw - ext4 /dev/sda2 rw\n"
                  "40 22 0:50 / %s rw - nfs4 host:/export rw\n" % (tmp_path / "nfs"))
    (tmp_path / "nfs").mkdir()
    assert fsutil.on_network_fs(str(tmp_path / "nfs" / "not" / "yet"), str(mi))
    assert not fsutil.on_network_fs(str(tmp_path / "local"), str(mi))


# --- state_dir -------------------------------------------------------------------

def test_the_databases_stay_in_the_home_by_default(home):
    assert registry.state_dir() == home
    assert ledger.db_path(home) == os.path.join(home, "usage", "ledger.db")
    assert history.db_path() == os.path.join(home, "history", "history.db")
    assert index.path() == os.path.join(home, "index.db")


def test_state_dir_moves_the_databases_but_not_the_rest(home, tmp_path):
    st = str(tmp_path / "state")
    _config(home, '[home]\nstate_dir = "%s"\n' % st)
    ledger.connect(home).close()
    history.connect().close()
    index.connect().close()
    for p in ("usage/ledger.db", "history/history.db", "index.db"):
        assert os.path.isfile(os.path.join(st, p)), p
    assert history.root() == os.path.join(home, "history")


def test_the_environment_overrides_state_dir(home, tmp_path, monkeypatch):
    _config(home, '[home]\nstate_dir = "%s"\n' % (tmp_path / "a"))
    monkeypatch.setenv("WPK_STATE_DIR", str(tmp_path / "b"))
    assert registry.state_dir() == str(tmp_path / "b")


def test_another_host_may_not_open_the_databases(home):
    _config(home, '[home]\nstate_host = "not-%s"\n' % registry.socket.gethostname())
    for opener in (lambda: ledger.connect(home), history.connect, index.connect):
        with pytest.raises(registry.ConfigError, match="state_host"):
            opener()


def test_the_state_host_may(home):
    _config(home, '[home]\nstate_host = "%s"\n' % registry.socket.gethostname())
    ledger.connect(home).close()


def test_a_wal_database_on_nfs_is_refused(home, monkeypatch):
    monkeypatch.setattr(fsutil, "on_network_fs", lambda p, *a: True)
    with pytest.raises(registry.ConfigError, match="network file system"):
        history.connect()
    with pytest.raises(registry.ConfigError, match="network file system"):
        ledger.connect(home)
    index.connect().close()                         # not WAL: allowed


def test_the_home_table_is_checked():
    assert not schema.validate_config({"home": {"state_dir": "~/x", "state_host": "hosta"}})
    bad = schema.validate_config({"home": {"state_dir": 3, "other": 1}})
    assert {p.field for p in bad} >= {"home.state_dir", "home.other"}


# --- spool: writes from a host that may not open the databases -----------------

from work_packet import livecard, scribe, spool  # noqa: E402


@pytest.fixture
def elsewhere(home):
    """This host shares the home but the databases are on another."""
    _config(home, '[home]\nstate_host = "not-%s"\n' % registry.socket.gethostname())
    return home


def test_a_changed_project_is_spooled_for_wpkd(elsewhere, monkeypatch):
    monkeypatch.setattr(livecard, "_entry_of", lambda d, h=None: {"name": "alpha"})
    monkeypatch.setattr(livecard, "update_project", lambda e, h=None: pytest.fail("opened"))
    livecard.mark("/x/a/journal.jsonl")
    livecard.mark("/x/b/journal.jsonl")
    assert livecard.flush() == ["alpha"]
    assert len(spool._pending("keep", elsewhere)) == 1          # one per project
    kept = []
    monkeypatch.setattr(registry, "get", lambda n, h=None: {"name": n})
    monkeypatch.setattr(livecard, "update_project", lambda e, h=None: kept.append(e["name"]))
    assert spool.ingest(elsewhere) == 1
    assert kept == ["alpha"] and not spool._pending("keep", elsewhere)


def test_a_model_call_note_is_spooled_and_written_by_wpkd(elsewhere, monkeypatch):
    scribe._note_call(elsewhere, "sid-1", "brief", {"wpid": "w1"})
    assert not os.path.exists(ledger.db_path(elsewhere))
    _config(elsewhere, "")                                      # now on the state host
    noted = []
    monkeypatch.setattr(ledger, "note_session",
                        lambda con, harness, sid, **kw: noted.append((sid, kw["purpose"], kw["wpid"])))
    spool.ingest(elsewhere)
    assert noted == [("sid-1", "brief", "w1")]


def test_a_spooled_call_waits_for_wpkd_and_gets_its_error(home, monkeypatch):
    got = []

    def harvest(data, h):
        got.append(data["entry"]["name"])
        if data["entry"]["name"] == "bad":
            raise RuntimeError("no run dir")
    monkeypatch.setitem(spool.HANDLERS, "harvest", harvest)
    monkeypatch.setattr(spool, "POLL_S", 0.05)
    stop = threading.Event()

    def wpkd():
        while not stop.is_set():
            spool.ingest(home)
            time.sleep(0.05)
    t = threading.Thread(target=wpkd)
    t.start()
    try:
        spool.call("harvest", {"entry": {"name": "ok"}}, home, timeout=10)
        with pytest.raises(spool.SpoolError, match="no run dir"):
            spool.call("harvest", {"entry": {"name": "bad"}}, home, timeout=10)
    finally:
        stop.set()
        t.join()
    assert got == ["ok", "bad"]
    assert not os.listdir(os.path.join(home, "spool", "done"))


def test_a_spooled_call_with_no_wpkd_times_out_and_is_withdrawn(elsewhere, monkeypatch):
    monkeypatch.setattr(spool, "POLL_S", 0.05)
    with pytest.raises(spool.SpoolError, match="did not answer"):
        spool.call("harvest", {"entry": {"name": "x"}}, elsewhere, timeout=0.3)
    assert not spool._pending("harvest", elsewhere)


def test_close_off_the_state_host_hands_the_harvest_to_wpkd(elsewhere, monkeypatch):
    from work_packet import closeout
    calls = []
    monkeypatch.setattr(spool, "call", lambda kind, data, h=None, **kw: calls.append(kind))
    closeout._harvest({"name": "p", "path": "/nowhere"}, elsewhere)
    assert calls == ["harvest"]


# --- the rest of the home, shared (Phase 7.3) ----------------------------------

def test_history_rebuild_is_refused_off_the_state_host(elsewhere):
    with pytest.raises(registry.ConfigError, match="state_host"):
        history.rebuild(elsewhere)
    assert not os.path.exists(history.db_path(elsewhere) + ".rebuild")


def _server_json(home, host, pid):
    import json
    with open(os.path.join(home, "server.json"), "w") as fp:
        json.dump({"host": host, "pid": pid, "url": "http://hosta:7878/"}, fp)


def test_server_json_from_another_host_is_taken_as_is(home):
    from work_packet.dash import server
    _server_json(home, "not-" + registry.socket.gethostname(), 2 ** 22 + 1)   # no such pid here
    assert server.read_state(home)["url"] == "http://hosta:7878/"
    _server_json(home, registry.socket.gethostname(), 2 ** 22 + 1)
    assert server.read_state(home) is None


def test_a_board_on_another_host_is_not_signalled(home, capsys):
    from work_packet import cli
    _server_json(home, "not-" + registry.socket.gethostname(), os.getpid())
    pid, _ = cli._wpkd_pid(home, None, "--stop")
    assert pid is None
    assert "runs on host not-" in capsys.readouterr().err
