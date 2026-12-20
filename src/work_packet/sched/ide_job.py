"""What an IDE job runs (plan Q5.2): start VS Code's server, publish where it
is once it is up, and wait. SIGTERM (the job cancelled, the IDE idle) stops it.

``python -m work_packet.sched.ide_job <server dir> [--transport T] [--launch ID [--collect S]] -- <server argv>``

``tcp-token`` (the default): the server listens on a free TCP port (``{port}``
in the argv is replaced by it); ``host:port`` goes to ``<server dir>/endpoint``.
The port is plaintext, so use it only on clusters where that is acceptable.

``mtls`` (docs/scheduler.md §8.1): the server listens on a **unix socket** in a
private directory on the node's local disk (``{sock}`` in the argv), and
``ide_relay`` listens on the TCP port with TLS 1.3 and a required client
certificate: only wpkd's (``<server dir>/client.crt``) is accepted. The job's
key stays on the node; ``server.crt``, ``fingerprint`` and, last, ``endpoint``
go to the server directory.

``--launch``: the server gets ``WPK_IDE_LAUNCH`` (``work_packet.ide_launch``),
and the launch gets this host. ``--collect S``: watch its sessions every S seconds.
"""

import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

from .. import fsutil
from ..model import parent_death_hook

LOCAL_ONLY_BAD = fsutil.NETWORK_FS
fstype = fsutil.fstype
SOCK_MAX = 90                # AF_UNIX paths are limited to about 104 bytes


def free_port():
    s = socket.socket()
    s.bind(("0.0.0.0", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def listening(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return True
    except OSError:
        return False


def collect(home, key, lid, server, every):
    """Watch the sessions under ``server`` here, on the exec host, until it ends
    (docs/vscode-monitor-plan.md §2.4): a daemon thread, so it never holds the
    job up. Its records go to the shared home."""
    import threading
    from .. import ide, ide_launch, ide_sessions, scribe

    def loop():
        c = None
        while True:
            done = server.poll() is not None
            try:
                if c is None:
                    rec = ide_launch.find(home, lid)
                    if rec is not None:
                        c = ide_sessions.Collector(home, rec, root=server.pid)
                if c is not None:
                    c.pass_once()
                    scribe.pass_once(home, ide.load_config(home))
            except Exception as e:          # keep watching; say why on the job's log
                print("wpk: session watch: %s" % e, file=sys.stderr, flush=True)
            if done:
                return
            time.sleep(every)
    threading.Thread(target=loop, name="wpk-ide-sessions", daemon=True).start()


WORK_S = 30                 # how often the server's tree is sampled
BUSY_FRAC = 0.05            # more CPU than this share of one core is work
AGENTS = ("claude", "codex")


def _stat(pid, proc="/proc"):
    """``(ppid, tty_nr, comm, cpu ticks with reaped children)`` or None."""
    try:
        with open(os.path.join(proc, str(pid), "stat")) as fp:
            s = fp.read()
    except OSError:
        return None
    comm = s[s.find("(") + 1:s.rfind(")")]
    f = s[s.rfind(")") + 2:].split()
    try:
        return int(f[1]), int(f[4]), comm, sum(int(x) for x in f[11:15])
    except (IndexError, ValueError):
        return None


def tree_work(root, proc="/proc"):
    """``{pid: cpu ticks}`` of the processes under ``root`` that are work: those
    in a terminal (they have a tty: shells, builds, simulations) and agents
    (claude, codex) with what they run. The server and its extensions' helpers
    have no tty and are not counted (docs/ide-idle-plan.md)."""
    st = {}
    for n in os.listdir(proc):
        if n.isdigit():
            s = _stat(int(n), proc)
            if s is not None:
                st[int(n)] = s
    kids = {}
    for pid, s in st.items():
        kids.setdefault(s[0], []).append(pid)
    out, todo = {}, [(c, False) for c in kids.get(root, ())]
    while todo:
        pid, agent = todo.pop()
        _, tty, comm, ticks = st[pid]
        agent = agent or comm in AGENTS
        if tty or agent:
            out[pid] = ticks
        todo.extend((c, agent) for c in kids.get(pid, ()))
    return out


def watch_work(d, server, every=WORK_S, proc="/proc"):
    """Every ``every`` s, write ``<d>/work``: ``{t, busy_at, cpu_s, procs}``.
    ``busy_at``: the last sample whose terminals and agents used more than
    ``BUSY_FRAC`` of a core. A daemon thread; the board reads the file to
    keep an IDE that works with no one at it (docs/ide-idle-plan.md)."""
    import json
    import threading
    from .. import fsutil as fs
    tck = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
    path = os.path.join(d, "work")

    def loop():
        prev, busy_at = None, None
        while server.poll() is None:
            try:
                cur = tree_work(server.pid, proc)
                cpu = 0.0
                if prev is not None:
                    cpu = sum(max(0, v - prev.get(p, 0)) for p, v in cur.items()) / tck
                    if cpu > BUSY_FRAC * every:
                        busy_at = time.time()
                prev = cur
                fs.atomic_write(path, json.dumps({"t": time.time(), "busy_at": busy_at,
                                                  "cpu_s": round(cpu, 2), "procs": len(cur)}) + "\n")
            except Exception as e:          # noqa: BLE001  keep watching; say why on the job's log
                print("wpk: work watch: %s" % e, file=sys.stderr, flush=True)
            time.sleep(every)
    threading.Thread(target=loop, name="wpk-ide-work", daemon=True).start()


def local_dir(environ=None, mountinfo="/proc/self/mountinfo", prefix="wpk-ide-"):
    """A new 0700 directory on this node's local disk with a short path, for the
    server's socket and the relay's key (a socket on NFS does not cross hosts,
    and a key must not be on shared storage)."""
    environ = os.environ if environ is None else environ
    for base in (environ.get("XDG_RUNTIME_DIR"), environ.get("TMPDIR"), "/tmp", "/dev/shm"):
        if not base or not os.path.isdir(base) or not os.access(base, os.W_OK):
            continue
        if fstype(base, mountinfo) in LOCAL_ONLY_BAD:
            continue
        try:
            d = tempfile.mkdtemp(prefix=prefix, dir=base)
        except OSError:
            continue
        if len(os.path.join(d, "s")) > SOCK_MAX:
            shutil.rmtree(d, ignore_errors=True)
            continue
        os.chmod(d, 0o700)
        return d
    raise OSError("no local directory with a short enough path for the server's socket")


def _stop_group(p, sig):
    if p is None:
        return
    try:
        os.killpg(p.pid, sig)
    except ProcessLookupError:
        pass


def _unlink(*paths):
    for p in paths:
        try:
            os.unlink(p)
        except FileNotFoundError:
            pass


def run_tcp(d, rest, started):
    port = free_port()
    cmd = [a.replace("{port}", str(port)) for a in rest]
    endpoint = os.path.join(d, "endpoint")
    p = None
    stopping = False

    def stop(signum, frame):
        nonlocal stopping
        stopping = True
        _stop_group(p, signal.SIGTERM)
    # Before the server starts: a SIGTERM while started() runs must not kill
    # this wrapper with the default action and leave the server running.
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    p = started(cmd)
    if stopping:                # stopped while it was starting
        _stop_group(p, signal.SIGTERM)
    try:
        while p.poll() is None and not listening(port):
            time.sleep(0.1)
        if p.poll() is None:
            tmp = endpoint + ".tmp"
            with open(tmp, "w") as fp:
                fp.write("%s:%d\n" % (socket.gethostname(), port))
            os.replace(tmp, endpoint)
        while True:
            try:
                return p.wait()
            except InterruptedError:
                continue
    finally:
        _unlink(endpoint, os.path.join(d, "work"))
        if p.poll() is None:
            _stop_group(p, signal.SIGKILL)


def run_mtls(d, rest, started):
    ld = local_dir()
    sock = os.path.join(ld, "s")
    cmd = [a.replace("{sock}", sock) for a in rest]
    server = relay = None
    stopping = False

    def stop(signum, frame):
        nonlocal stopping
        stopping = True
        _stop_group(server, signal.SIGTERM)
        if relay is not None and relay.poll() is None:
            relay.terminate()
    # Before the server starts, as in run_tcp.
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    server = started(cmd)
    if stopping:
        _stop_group(server, signal.SIGTERM)
    try:
        while server.poll() is None and not os.path.exists(sock):
            time.sleep(0.1)
        if server.poll() is not None:
            return server.returncode
        relay = subprocess.Popen([sys.executable, "-m", "work_packet.sched.ide_relay", "--sock", sock,
                                  "--client-cert", os.path.join(d, "client.crt"),
                                  "--key-dir", os.path.join(ld, "key"), "--publish-dir", d],
                                 stdin=subprocess.DEVNULL)
        while server.poll() is None and relay.poll() is None:
            time.sleep(0.2)
        if relay.poll() is not None and server.poll() is None:      # the relay failed: nothing could reach the server
            _stop_group(server, signal.SIGTERM)
            return relay.returncode or 1
        return server.returncode
    finally:
        _unlink(os.path.join(d, "endpoint"), os.path.join(d, "server.crt"), os.path.join(d, "fingerprint"),
                os.path.join(d, "features"), os.path.join(d, "work"))
        if relay is not None and relay.poll() is None:
            relay.terminate()
            try:
                relay.wait(5)
            except subprocess.TimeoutExpired:
                relay.kill()
        if server.poll() is None:
            _stop_group(server, signal.SIGKILL)
        shutil.rmtree(ld, ignore_errors=True)


def for_this_host(home, rest):
    """``rest`` with ``{platform}`` filled in for this host, and that build of
    the VS Code release got when it is not here yet (docs/ide-direct-server-plan.md
    §3). Raises ``ide_releases.ReleaseError``."""
    if not any("{platform}" in a for a in rest):
        return rest
    from .. import ide_releases
    plat = ide_releases.platform()
    out = [a.replace("{platform}", plat) for a in rest]
    for a in out:
        m = re.search(r"/releases/[^/]+/([0-9a-f]{40})/bin/code-server\Z", a)
        if m and not os.path.exists(a):
            print("ide_job: getting VS Code's server %s for %s" % (m.group(1)[:7], plat),
                  file=sys.stderr, flush=True)
            ide_releases.install(home, m.group(1), plat)
    return out


def main(argv):
    d, rest = argv[0], argv[argv.index("--") + 1:]
    opts = argv[1:argv.index("--")]
    transport = opts[opts.index("--transport") + 1] if "--transport" in opts else "tcp-token"
    lid = opts[opts.index("--launch") + 1] if "--launch" in opts else None
    home, key = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(d)))), \
        os.path.basename(os.path.abspath(d))
    try:
        rest = for_this_host(home, rest)
    except Exception as e:      # noqa: BLE001  ReleaseError, or no network on the node
        print("ide_job: cannot run VS Code's server here: %s" % e, file=sys.stderr)
        return 1

    def started(cmd):
        """Start the server; with ``--launch``, tell the launch and watch its sessions."""
        from .. import ide_launch
        env = ide_launch.server_env(lid, key)
        # Its own session, so a stop reaches its whole group. That also puts it
        # out of reach of a stop sent to this wrapper's group, so if this
        # wrapper is SIGKILLed (KILL_AFTER_S, a test's teardown) the kernel
        # sends the server SIGTERM, as a normal stop would.
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, start_new_session=True, env=env,
                             preexec_fn=parent_death_hook(signal.SIGTERM))
        if lid:
            try:
                ide_launch.update(home, key, lid, host=socket.gethostname(), pid=p.pid)
            except OSError:
                pass
        if lid and "--collect" in opts:
            collect(home, key, lid, p, float(opts[opts.index("--collect") + 1]))
        watch_work(d, p, float(os.environ.get("WPK_IDE_WORK_S") or WORK_S))
        return p

    if transport == "mtls":
        return run_mtls(d, rest, started)
    return run_tcp(d, rest, started)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
