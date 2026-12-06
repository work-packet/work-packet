"""The channel: steps on any host reach wpkd here (docs/dfm-relay-plan.md §2).

A step's runner (``dfmrelay.py``) dials ``server.json``'s ``channel`` address
over TCP, TLS 1.3, both certificates pinned (``sched/ide_tls.py``, the roles of
the IDE relay reversed). It carries one thing for now: the step's DFM events,
the bytes of its ``steps/NNNN/dfm-events.jsonl``.

    runner -> {"hello": 1, "key", "wpid", "step", "attempt", "host", "job"}
    wpkd   -> {"from": <bytes of the stream already journaled>}
    runner -> the stream's lines from there; now and then {"sync": 1}
    wpkd   -> {"ack": <bytes journaled>}, after each sync

wpkd keeps the offset per stream (``events.relay_offset``), so a runner that
reconnects, or a wpkd that restarts, resends nothing it has (and the
collector's per-run seq check drops what slips between a write and its save).

Certificates: wpkd's key stays on its own disk (``[home] state_dir``/channel);
its certificate, and the one client certificate the jobs use, are in
``$WPK_HOME/channel`` (0700), where every host of the home reads them.
"""

import asyncio
import contextlib
import json
import logging
import os
import shutil
import socket

from . import events

log = logging.getLogger("wpk.dash")

HELLO_S = 10
DAYS = 3650


def shared_dir(home):
    return os.path.join(home, "channel")


def _private(d):
    os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def certs(home):
    """``{"server_key", "server_crt", "client_key", "client_crt"}``, made once.
    ``server_crt`` is the published copy, the one the jobs pin."""
    from .. import registry
    from ..sched import ide_tls
    sd, ld = _private(shared_dir(home)), _private(os.path.join(registry.state_dir(home),
                                                               "channel"))
    p = {"server_key": os.path.join(ld, "server.key"), "server_crt": os.path.join(sd, "server.crt"),
         "client_key": os.path.join(sd, "client.key"), "client_crt": os.path.join(sd, "client.crt")}
    own = os.path.join(ld, "server.crt")
    if not (os.path.exists(p["server_key"]) and os.path.exists(own)):
        ide_tls.make_cert(p["server_key"], own, DAYS, "wpkd-channel")
    if not os.path.exists(p["server_crt"]) or ide_tls.fingerprint(own) != ide_tls.fingerprint(
            p["server_crt"]):
        tmp = p["server_crt"] + ".tmp"
        shutil.copyfile(own, tmp)
        os.replace(tmp, p["server_crt"])
    if not (os.path.exists(p["client_key"]) and os.path.exists(p["client_crt"])):
        ide_tls.make_cert(p["client_key"], p["client_crt"], DAYS, "wpk-step")
    p["server_crt_own"] = own
    return p


def _listener(port):
    """One socket on every address, IPv6 and IPv4 alike: with port 0, separate
    sockets per family would each get a different port."""
    try:
        s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        addr = ("::", port)
    except OSError:
        s, addr = socket.socket(socket.AF_INET, socket.SOCK_STREAM), ("0.0.0.0", port)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(addr)
        s.listen(64)
    except OSError:
        s.close()
        raise
    return s


class Channel:
    """wpkd's end: one TLS server on the board's loop, on every address."""

    def __init__(self, home, coll, port=0):
        self.home = home
        self.coll = coll
        self.port = port
        self.server = None
        self.addr = None
        self.live = {}              # stream key -> its connection's task
        self.conns = set()

    async def start(self):
        from ..sched import ide_tls
        p = certs(self.home)
        ctx = ide_tls.pinned_server_context(p["server_crt_own"], p["server_key"], p["client_crt"])
        sock = _listener(self.port)
        self.port = sock.getsockname()[1]
        self.server = await asyncio.start_server(self._serve, sock=sock, ssl=ctx,
                                                 limit=events.LINE_MAX)
        self.addr = "%s:%d" % (socket.gethostname(), self.port)
        return self

    async def stop(self):
        if self.server is None:
            return
        self.server.close()
        for t in list(self.conns):
            t.cancel()
        await asyncio.gather(*self.conns, return_exceptions=True)
        with contextlib.suppress(Exception):    # 3.12 waits for every connection here
            await asyncio.wait_for(self.server.wait_closed(), 5)
        self.server = None

    async def _serve(self, reader, writer):
        task = asyncio.current_task()
        self.conns.add(task)
        rel, why = None, "eof"
        try:
            try:
                hello = json.loads(await asyncio.wait_for(reader.readline(), HELLO_S))
                key = hello["key"]
            except (asyncio.TimeoutError, ValueError, KeyError, TypeError):
                why = "no hello"
                return
            if hello.get("hello") != 1 or not isinstance(key, str) or not events.KEY_RE.match(key):
                why = "bad hello"
                return
            old = self.live.get(key)
            if old is not None and old is not task:     # the runner reconnected first
                old.cancel()
                with contextlib.suppress(BaseException):
                    await old
            self.live[key] = task
            rel = events.Relayed(self.coll, key)
            log.debug("channel: %s from %s (job %s)", key, hello.get("host"), hello.get("job"))
            writer.write(b'{"from": %d}\n' % rel.off)
            await writer.drain()
            while True:
                try:
                    line = await reader.readline()
                except (asyncio.LimitOverrunError, ValueError):
                    why = "line too long"
                    break
                if not line:
                    break
                if line.startswith(b'{"sync"'):
                    rel.save()
                    writer.write(b'{"ack": %d}\n' % rel.off)
                    await writer.drain()
                    continue
                if not line.endswith(b"\n"):
                    break                   # torn at eof: the runner resends it
                if not rel.feed(line):
                    why = "rejected"
                    break
        except asyncio.CancelledError:
            why = "board stopped"
        except (ConnectionError, OSError):
            why = "reset"
        finally:
            if rel is not None:
                rel.save()
                rel.close(why)
                if self.live.get(rel.key) is task:
                    del self.live[rel.key]
            writer.close()
            self.conns.discard(task)
