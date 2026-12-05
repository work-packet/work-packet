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
