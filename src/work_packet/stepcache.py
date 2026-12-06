"""Finished steps, read once (docs/dash-scan-plan.md A).

A step folder that has committed, or a failed attempt that has been marked
final, does not change, yet every board build used to re-read it: about five
file calls per step, every poll, round trips each on NFS. Here the summaries the
board (``dash.data.steps``) and the stats (``stats.packet_steps``) derive from a
finished folder are kept by its path:

- in memory, for the process;
- in ``[home] state_dir``/board.db, on local disk, so a restarted wpkd does not
  read 30k files over NFS again. Only the state host writes it; elsewhere the
  cache is memory only. It is a cache: delete it and it fills again.

Nothing is checked per lookup. Instead ``sweep`` re-stats a bounded slice of the
records each board build (the folder's mtime, which an atomic write into it
changes, and meta.json's), so a late change to a "finished" folder shows within
a few minutes and a poll never pays for all of them.
"""

import logging
import os
import pickle
import sqlite3
import threading

log = logging.getLogger(__name__)

VERSION = 1                  # bump when a cached value's shape changes: the old ones go
SWEEP_N = 200                # records re-checked per board build

_lock = threading.Lock()
_mem = {}                    # (tag, folder) -> (signature, pickled value)
_order = []                  # keys, for the sweep's round robin
_pos = 0
_db = {}                     # path of board.db -> connection, or None (not to be used)
_paths = {}                  # home -> path of its board.db


def signature(d):
    """The folder's and its meta.json's stat, or None when either is gone."""
    try:
        a, b = os.stat(d), os.stat(os.path.join(d, "meta.json"))
    except OSError:
        return None
    return (a.st_mtime_ns, a.st_ino, b.st_mtime_ns, b.st_size, b.st_ino)


def _path(h):
    from . import registry
    return os.path.join(registry.state_dir(h), "board.db")


def _con(h):
    """board.db for this home, or None: not the state host, a network file
    system, or it can't be opened. Never raises."""
    from . import registry
    path = _paths.get(h)
    if path is None:
        try:
            path = _paths[h] = _path(h)
        except Exception:               # noqa: BLE001  config unreadable: memory only
            return None
    if path in _db:
        return _db[path]
    con = None
    try:
        registry.check_state_db(path, h)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        con = sqlite3.connect(path, check_same_thread=False, timeout=5)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")   # a cache: a lost last write is refilled
        con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        got = con.execute("SELECT value FROM meta WHERE key='version'").fetchone()
        if got is None or got[0] != str(VERSION):
            con.execute("DROP TABLE IF EXISTS step")
            con.execute("INSERT OR REPLACE INTO meta VALUES ('version', ?)", (str(VERSION),))
        con.execute("CREATE TABLE IF NOT EXISTS step (tag TEXT, dir TEXT, sig TEXT, "
                    "value BLOB, PRIMARY KEY (tag, dir))")
        con.commit()
        for tag, d, sig, blob in con.execute("SELECT tag, dir, sig, value FROM step"):
            key = (tag, d)
            if key not in _mem:
                _order.append(key)
            _mem[key] = (tuple(int(x) for x in sig.split(",")), blob)
    except Exception:                   # noqa: BLE001  a cache: carry on without it
        log.debug("board.db not used", exc_info=True)
        if con is not None:
            con.close()
        con = None
    _db[path] = con
    return con


def get(h, tag, d):
    """The value kept for folder ``d``, or None."""
    with _lock:
        _con(h)
        hit = _mem.get((tag, d))
    return None if hit is None else pickle.loads(hit[1])


def put(h, tag, d, value):
    """Keep ``value`` for the finished folder ``d``."""
    sig = signature(d)
    if sig is None:
        return
    try:
        blob = pickle.dumps(value, pickle.HIGHEST_PROTOCOL)
    except (pickle.PicklingError, TypeError, AttributeError):
        return
    with _lock:
        con = _con(h)
        key = (tag, d)
        if key not in _mem:
            _order.append(key)
        _mem[key] = (sig, blob)
        if con is not None:
            try:
                con.execute("INSERT OR REPLACE INTO step VALUES (?, ?, ?, ?)",
                            (tag, d, ",".join(map(str, sig)), blob))
                con.commit()
            except sqlite3.Error:
                log.debug("board.db write", exc_info=True)


def _drop(con, keys):
    for key in keys:
        _mem.pop(key, None)
    if con is not None and keys:
        try:
            con.executemany("DELETE FROM step WHERE tag=? AND dir=?", keys)
            con.commit()
        except sqlite3.Error:
            log.debug("board.db delete", exc_info=True)


def sweep(h, n=SWEEP_N):
    """Re-check ``n`` records, round robin; drop those whose folder changed or
    went away. Returns how many were dropped."""
    global _pos
    with _lock:
        con = _con(h)
        if not _order:
            return 0
        _pos %= len(_order)
        batch = _order[_pos:_pos + n]
        _pos += len(batch)
        snap = [(k, _mem.get(k)) for k in batch]
    stale = [k for k, hit in snap if hit is None or signature(k[1]) != hit[0]]
    with _lock:
        _drop(con, stale)
        if stale:
            gone = set(stale)
            _order[:] = [k for k in _order if k not in gone]
    return len(stale)


def forget(h, d):
    """Drop every record of folder ``d`` (a writer that knows it changed it)."""
    with _lock:
        con = _con(h)
        keys = [k for k in _mem if k[1] == d]
        _drop(con, keys)
        if keys:
            _order[:] = [k for k in _order if k[1] != d]


def clear():
    """Forget the memory side (tests; board.db is left)."""
    global _pos
    with _lock:
        _mem.clear()
        del _order[:]
        _pos = 0
        for con in _db.values():
            if con is not None:
                con.close()
        _db.clear()
        _paths.clear()
