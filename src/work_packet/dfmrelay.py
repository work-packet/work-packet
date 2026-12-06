"""DFM events through the step's runner (docs/dfm-relay-plan.md).

``wpk step`` listens on a Unix socket in a node-local directory and points the
model's environment at it, in place of wpkd's own socket (which on another host
is a file nobody listens on). Each line a ``dfm run`` sends is checked as the
collector checks it and appended to ``steps/NNNN/dfm-events.jsonl``, with the
runner's own ``conn.open`` / ``conn.close`` (``src: "wpk"``), which now carry
the host and the batch job as well as the pid.

A second thread sends that file to wpkd over the channel (``dash/channel.py``)
as it grows, and resends from wpkd's offset after a reconnect. Whatever wpkd
has not acknowledged when the step ends goes to the spool (kind ``dfm``), and
wpkd reads it from the file. The file is the record either way.
"""

import contextlib
import json
import logging
import os
import secrets
import shutil
import socket
import ssl
import struct
import threading
import time

from .dash import events

log = logging.getLogger(__name__)

FILE = "dfm-events.jsonl"
SEND_S = 0.5                # how often new lines go to wpkd
BACKOFF_MAX_S = 30.0
FINAL_S = 5.0               # at the step's end, how long to try before the spool
CHUNK = 1 << 20
IO_S = 10.0


def _peer_pid(conn):
    try:
        cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        return struct.unpack("3i", cred)[0]
    except (OSError, struct.error):
        return None


def channel_addr(home):
    """``(host, port)`` from ``server.json``, or None. Not checked for liveness:
    wpkd may be on another host, and a dead address only fails to connect."""
    try:
        with open(os.path.join(home, "server.json")) as fp:
            addr = json.load(fp).get("channel")
        host, port = addr.rsplit(":", 1)
        return host, int(port)
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def client_context(home):
    from .dash import channel
    from .sched import ide_tls
    d = channel.shared_dir(home)
    return ide_tls.pinned_client_context(os.path.join(d, "client.crt"),
                                         os.path.join(d, "client.key"),
                                         os.path.join(d, "server.crt"))


class Relay:
    def __init__(self, home, step_dir, wpid, step, attempt, run_no, environ=None):
        environ = os.environ if environ is None else environ
        self.home = home
        self.path = os.path.join(step_dir, FILE)
        self.key = "%s.%d.%d.%s" % (wpid, step, run_no, secrets.token_hex(4))
        self.host = socket.gethostname()
        self.job = environ.get("SLURM_JOB_ID") or environ.get("LSB_JOBID") or None
        self.ident = {"wpid": wpid, "step": step, "attempt": attempt}
        self.dir = self.sock_path = self.srv = self.fp = None
        self.lock = threading.Lock()
        self.owner = {}             # sid -> the peer pid that first named it
        self.conns = set()
        self.threads = []
        self.stopping = threading.Event()
        self.closed = threading.Event()     # the file is complete
        self.acked = 0
        self.spooled = False

    # --- the local sink ------------------------------------------------------

    def start(self, env):
        """Listen, and point ``env`` (the model's) here instead of wpkd's socket."""
        from .sched.ide_job import local_dir
        self.dir = local_dir(prefix="wpk-dfm-")
        self.sock_path = os.path.join(self.dir, "s")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            srv.bind(self.sock_path)
            os.chmod(self.sock_path, 0o600)
            srv.listen(16)
            srv.settimeout(0.2)
        except OSError:
            srv.close()
            shutil.rmtree(self.dir, ignore_errors=True)
            raise
        self.srv = srv
        events.unexport_env(events.sock_path(self.home, env), env)
        events.export_env(self.sock_path, env)
        for name, fn in (("wpk-dfm-sink", self._accept), ("wpk-dfm-send", self._send_loop)):
            t = threading.Thread(target=fn, name=name, daemon=True)
            t.start()
            self.threads.append(t)
        return self

    def _accept(self):
        while not self.stopping.is_set():
            try:
                conn, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.settimeout(None)
            t = threading.Thread(target=self._serve, args=(conn,), name="wpk-dfm-conn",
                                 daemon=True)
            with self.lock:
                self.conns.add(conn)
            t.start()

    def _write(self, data):
        with self.lock:
            if self.fp is None:
                if self.closed.is_set():
                    return
                self.fp = open(self.path, "ab")
            self.fp.write(data)
            self.fp.flush()

    def _own(self, sid, ev, **kw):
        rec = dict(v=1, src="wpk", sid=sid, t=round(time.time(), 3), ev=ev, **kw)
        self._write((json.dumps(rec) + "\n").encode())

    def _serve(self, conn):
        peer, mine, ended, why = _peer_pid(conn), set(), set(), "eof"
        try:
            rf = conn.makefile("rb")
            while True:
                raw = rf.readline(events.LINE_MAX + 1)
                if not raw:
                    break
                if len(raw) > events.LINE_MAX or not raw.endswith(b"\n"):
                    why = "line too long" if len(raw) > events.LINE_MAX else "eof"
                    break
                sid = self._check(raw, peer)
                if sid is None:
                    continue
                if sid not in mine:
                    if len(mine) >= events.SIDS_PER_CONN:
                        why = "rejected"
                        break
                    mine.add(sid)
                    self._own(sid, "conn.open", peer=peer, host=self.host, job=self.job,
                              **self.ident)
                self._write(raw)
                if b'"run.end"' in raw and json.loads(raw).get("ev") == "run.end":
                    ended.add(sid)
        except (OSError, ValueError):
            why = "step ended" if self.stopping.is_set() else "reset"
        finally:
            if self.stopping.is_set() and why == "eof":
                why = "step ended"
            for sid in mine - ended:
                self._own(sid, "conn.close", why=why)
            with self.lock:
                for sid in mine:
                    if self.owner.get(sid) == peer:
                        del self.owner[sid]
                self.conns.discard(conn)
            with contextlib.suppress(OSError):
                conn.close()

    def _check(self, raw, peer):
        """The run's sid when the line is journaled (as ``events._Conn.take``)."""
        try:
            ev = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(ev, dict) or ev.get("v") != 1 or not isinstance(ev.get("src"), str):
            return None
        sid = ev.get("sid")
        if not isinstance(sid, str) or not events.SID_RE.match(sid):
            return None
        with self.lock:
            if self.owner.setdefault(sid, peer) != peer:
                return None
        return sid

    # --- to wpkd ---------------------------------------------------------------

    def _size(self):
        try:
            return os.path.getsize(self.path)
        except OSError:
            return 0

    def _connect(self):
        addr = channel_addr(self.home)
        if addr is None:
            return None
        ctx = client_context(self.home)
        raw = socket.create_connection(addr, timeout=IO_S)
        try:
            s = ctx.wrap_socket(raw)
        except (OSError, ssl.SSLError):
            raw.close()
            raise
        rf = s.makefile("rb")
        hello = dict(hello=1, key=self.key, host=self.host, job=self.job, **self.ident)
        s.sendall((json.dumps(hello) + "\n").encode())
        self.acked = int(json.loads(rf.readline(4096))["from"])
        return s, rf

    def _push(self, ch):
        """Send what wpkd hasn't got, up to the last whole line; wait for the ack."""
        s, rf = ch
        size = self._size()
        if size <= self.acked:
            return
        with open(self.path, "rb") as fp:
            fp.seek(self.acked)
            data = fp.read(min(size - self.acked, CHUNK))
        cut = data.rfind(b"\n") + 1
        if cut == 0:
            return                              # one line longer than CHUNK: never sent
        s.sendall(data[:cut] + b'{"sync": 1}\n')
        self.acked = int(json.loads(rf.readline(4096))["ack"])

    def _send_loop(self):
        ch, wait, deadline = None, 0.0, None
        while True:
            if self.closed.is_set() and deadline is None:
                deadline = time.time() + FINAL_S
            done = self.closed.is_set() and self.acked >= self._size()
            if done or (deadline is not None and time.time() >= deadline):
                break
            if self._size() > self.acked:
                try:
                    if ch is None:
                        ch = self._connect()
                        if ch is None and self.closed.is_set():
                            break               # no channel at all: the spool, at once
                    if ch is not None:
                        self._push(ch)
                    wait = 0.0
                except (OSError, ssl.SSLError, ValueError, KeyError, TypeError) as e:
                    log.debug("dfm relay %s: channel: %s", self.key, e)
                    if ch is not None:
                        with contextlib.suppress(OSError):
                            ch[0].close()
                    ch = None
                    wait = min(max(wait * 2, 1.0), BACKOFF_MAX_S)
            if deadline is None:
                self.closed.wait(wait or SEND_S)    # the end wakes it at once
            else:
                time.sleep(min(wait or 0.05, max(0.0, deadline - time.time())))
        if ch is not None:
            with contextlib.suppress(OSError):
                ch[0].close()

    # --- the end ---------------------------------------------------------------

    def stop(self):
        """Close the sink (a ``dfm`` still running loses it: ``conn.close``), send
        the rest, and leave whatever wpkd hasn't got to the spool."""
        self.stopping.set()
        with contextlib.suppress(OSError):
            self.srv.close()
        with self.lock:
            conns = list(self.conns)
        for c in conns:
            with contextlib.suppress(OSError):
                c.shutdown(socket.SHUT_RDWR)
        deadline = time.time() + 2
        while time.time() < deadline:
            with self.lock:
                if not self.conns:
                    break
            time.sleep(0.02)
        with self.lock:
            self.closed.set()
            if self.fp is not None:
                self.fp.close()
        for t in self.threads:
            t.join(FINAL_S + IO_S)
        shutil.rmtree(self.dir, ignore_errors=True)
        if self._size() > self.acked:
            from . import spool
            try:
                spool.put("dfm", {"key": self.key, "file": self.path}, self.home)
                self.spooled = True
            except OSError:
                log.warning("dfm relay %s: could not spool for wpkd", self.key, exc_info=True)


def start(home, step_dir, wpid, step, attempt, run_no, env):
    """A started Relay with ``env`` pointed at it, or None (``env`` untouched):
    DFM events must never fail a step."""
    try:
        return Relay(home, step_dir, wpid, step, attempt, run_no).start(env)
    except Exception:                   # noqa: BLE001
        log.warning("dfm relay: not started; this step's DFM runs will not show",
                    exc_info=True)
        return None
