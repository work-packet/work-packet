"""Writes to the databases from a host that may not open them
(docs/it-bringup-plan.md Phase 3.2).

With ``[home] state_host`` set, only that host opens ``index.db``,
``usage/ledger.db`` and ``history/history.db``. Another host sharing the home
over NFS leaves a small JSON file in ``$WPK_HOME/spool/<kind>/`` instead, and
wpkd (on the state host) does the write in ``ingest``:

- ``keep``: a project's card and history changed (``livecard.flush``); wpkd
  rebuilds them from the journals. One file per project, so repeats coalesce.
- ``note``: a model call to record in the ledger (``scribe._note_call``).
- ``harvest``: ``wpk close`` must keep a project's history before it moves or
  deletes anything, so it waits for wpkd's answer in ``spool/done/<id>.json``.
- ``dfm``: a step's DFM events that the channel didn't carry before the step
  ended (``dfmrelay.py``); wpkd reads them from the step's file. Any host,
  the state host too.
"""

import hashlib
import json
import logging
import os
import secrets
import socket
import time

from . import fsutil, registry

log = logging.getLogger(__name__)

KINDS = ("keep", "note", "harvest", "dfm")
WAIT_S = 600.0
POLL_S = 0.5


class SpoolError(Exception):
    pass


def _dir(kind, h=None):
    return os.path.join(h or registry.home(), "spool", kind)


def put(kind, data, h=None, key=None):
    """Leave ``data`` for wpkd. ``key``: a file per key (a later put replaces
    an earlier one). Returns the request's id."""
    d = _dir(kind, h)
    os.makedirs(d, exist_ok=True)
    rid = key or "%d-%s-%d-%s" % (time.time() * 1000, socket.gethostname(), os.getpid(),
                                  secrets.token_hex(4))
    fsutil.atomic_write(os.path.join(d, rid + ".json"), json.dumps(data))
    return rid


def key_of(text):
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def call(kind, data, h=None, timeout=WAIT_S):
    """``put`` and wait for wpkd's answer: its result, or SpoolError."""
    done = _dir("done", h)
    os.makedirs(done, exist_ok=True)        # as in _pending
    rid = put(kind, data, h)
    path = os.path.join(done, rid + ".json")
    end = time.time() + timeout
    while time.time() < end:
        try:
            os.listdir(done)                # refreshes an NFS client's view of the directory
            with open(path, encoding="utf-8") as fp:
                ans = json.load(fp)
        except (OSError, ValueError):
            time.sleep(POLL_S)
            continue
        os.unlink(path)
        if ans.get("error"):
            raise SpoolError(ans["error"])
        return ans.get("result")
    try:                                    # withdrawn, unless wpkd took it meanwhile
        os.unlink(os.path.join(_dir(kind, h), rid + ".json"))
    except OSError:
        pass
    raise SpoolError("wpkd on %s did not answer in %d s: is it running?"
                     % (registry.state_host(h) or "the state host", timeout))


def _pending(kind, h):
    d = _dir(kind, h)
    try:
        # made, not just looked for: the NFS client caches a missing directory
        # (about 30 s), so the first request would wait that long
        os.makedirs(d, exist_ok=True)
        names = sorted(n for n in os.listdir(d) if n.endswith(".json") and not n.startswith("."))
    except OSError:
        return []
    return [(n[:-5], os.path.join(d, n)) for n in names]


def _keep(data, h):
    from . import livecard
    e = registry.get(data["name"], h)
    if e is not None:                       # gone (closed meanwhile): nothing to keep
        livecard.update_project(e, h)


def _note(data, h):
    from . import ledger
    con = ledger.connect(h)
    try:
        ledger.note_session(con, "claude", data["sid"], how="model-call", source="model-call",
                            client="wpk", purpose=data.get("purpose"), wpid=data.get("wpid"))
        con.commit()
    finally:
        con.close()


def _harvest(data, h):
    from . import closeout
    closeout._harvest(data["entry"], h)


def _dfm(data, h):
    from . import dfmrelay
    from .dash import events
    path = data["file"]
    if os.path.basename(path) != dfmrelay.FILE:
        raise ValueError("not a step's DFM events: %s" % path)
    events.ingest_file(h or registry.home(), data["key"], path)


HANDLERS = {"keep": _keep, "note": _note, "harvest": _harvest, "dfm": _dfm}


def ingest(h=None):
    """Do every spooled write (wpkd, on the state host). Returns how many."""
    n = 0
    for kind in KINDS:
        for rid, path in _pending(kind, h):
            try:
                with open(path, encoding="utf-8") as fp:
                    data = json.load(fp)
                os.unlink(path)
            except (OSError, ValueError):
                continue                    # half seen, or withdrawn: the next pass
            ans = {}
            try:
                HANDLERS[kind](data, h)
            except Exception as ex:         # noqa: BLE001  reported to the caller, if one waits
                log.warning("spooled %s %s failed: %s", kind, rid, ex)
                ans = {"error": str(ex)}
            if kind == "harvest":
                os.makedirs(_dir("done", h), exist_ok=True)
                fsutil.atomic_write(os.path.join(_dir("done", h), rid + ".json"),
                                    json.dumps(ans))
            n += 1
    return n
