import os, sys, time, warnings, logging, sqlite3
_c = sqlite3.connect
def _ro(p, *a, **k):
    p = str(p)
    if p.startswith("file:") and "immutable" not in p:
        print("  [sqlite uri]", p, file=sys.stderr)
        p = p + ("&" if "?" in p else "?") + "immutable=1"
    elif p != ":memory:" and not p.startswith("file:"):
        print("  [sqlite ro]", p, file=sys.stderr)
        k["uri"] = True; p = "file:%s?mode=ro&immutable=1" % p
    return _c(p, *a, **k)
sqlite3.connect = _ro
warnings.filterwarnings("ignore")
from work_packet import registry, fsutil, history
history.connect = lambda h=None, path=None: sqlite3.connect(path or history.db_path(h))
from work_packet.dash import data, app as dapp
h = registry.home()
mode = sys.argv[1]
def t(label, fn):
    t0 = time.perf_counter(); r = fn(); print("%-28s %.3fs" % (label, time.perf_counter() - t0), flush=True); return r
if mode == "board":
    for i in range(int(sys.argv[2]) if len(sys.argv) > 2 else 1):
        t("data.board #%d" % i, lambda: data.board(h, rows=[]))
    print("fsutil stats", fsutil._stats, "cache size", len(fsutil._cache))
else:
    from starlette.testclient import TestClient
    c = TestClient(dapp.create_app(h))
    for i in range(int(sys.argv[2]) if len(sys.argv) > 2 else 1):
        for u in sys.argv[3].split(","):
            r = t("GET %s #%d" % (u, i), lambda: c.get(u))
            print("   status", r.status_code, len(r.content))
    print("fsutil stats", fsutil._stats, "cache size", len(fsutil._cache))
