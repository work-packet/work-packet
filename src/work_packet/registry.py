"""The runner home: ``$WPK_HOME`` or ``~/.wpk`` (spec §2)."""

import copy
import os
import socket

from . import clock, fsutil, layout, schema
from .tomlio import load_toml, save_toml



class ConfigError(Exception):
    pass


class LookupFailed(Exception):
    pass


_homes = {}      # the home asked for -> the home found, once it exists


def home():
    """``$WPK_HOME``, else ``~/.wpk``. A home still at its old name,
    ``.work-packet``, is renamed on first use (docs/wpk-rename-plan.md R2)."""
    want = os.path.abspath(os.environ.get("WPK_HOME") or
                           os.path.join(os.path.expanduser("~"), layout.DOT))
    got = _homes.get(want)
    if got is None:
        got = _settle(want)
        if os.path.lexists(got):
            _homes[want] = got
    return got


def _settle(want):
    """The home to use for ``want``. ``.../.wpk`` missing beside a
    ``.work-packet``: rename that. ``.../.work-packet`` missing beside a
    ``.wpk`` (an old ``WPK_HOME`` setting, after the move): use the ``.wpk``."""
    if os.path.lexists(want):
        return want
    parent, base = os.path.split(want)
    if base == layout.DOT:
        old = os.path.join(parent, layout.OLD_DOT)
        if os.path.lexists(old):
            try:
                os.rename(old, want)
            except FileNotFoundError:      # another process moved it first
                pass
            except OSError as e:
                import sys
                print("wpk: cannot rename %s to %s: %s; using the old name"
                      % (old, want, e), file=sys.stderr)
                return old
    elif base == layout.OLD_DOT:
        new = os.path.join(parent, layout.DOT)
        if os.path.lexists(new):
            return new
    return want


def state_dir(h=None):
    """Where the SQLite databases live (``index.db``, ``usage/ledger.db``,
    ``history/history.db``): ``$WPK_STATE_DIR``, else ``[home] state_dir``, else
    the home itself. SQLite's WAL mode needs a local disk, so a home on NFS
    shared by several hosts sets this to a directory on one host's disk."""
    h = h or home()
    v = os.environ.get("WPK_STATE_DIR") or (load_config_file(h).get("home") or {}).get("state_dir")
    return _expand(v) if v else h


def state_host(h=None):
    """``[home] state_host``: the one host that opens the databases, or None."""
    return (load_config_file(h).get("home") or {}).get("state_host")


def is_state_host(h=None):
    """True unless ``[home] state_host`` names another host. Elsewhere, writes go
    to wpkd through ``spool``."""
    want, me = state_host(h), socket.gethostname()
    return not want or want in (me, me.split(".")[0])


def check_state_db(path, h=None, wal=True, here=True):
    """Raise ConfigError unless this process may open the database at ``path``.

    ``here``: the database is in ``state_dir``, so if ``[home] state_host`` is
    set, only that host opens it (another host would make its own copy, or
    share a WAL database over NFS). ``wal``: refuse a path on a network file
    system, where WAL corrupts the database silently."""
    if here and not is_state_host(h):
        want, me = state_host(h), socket.gethostname()
        raise ConfigError("wpk's databases are on %s ([home] state_host), not %s: "
                          "run this on %s" % (want, me, want))
    if wal and fsutil.on_network_fs(os.path.dirname(path)):
        raise ConfigError("%s is on a network file system, where SQLite's WAL mode is "
                          "unsafe: set [home] state_dir in config.toml (or $WPK_STATE_DIR) "
                          "to a directory on this host's own disk" % path)


def projects_dir(h=None):
    return os.path.join(h or home(), "projects")


SITE_CONFIG = "/etc/wpk/config.toml"


def site_config_path():
    """The site's ``config.toml``: ``$WPK_SITE_CONFIG`` (set but empty: none),
    else ``/etc/wpk/config.toml``."""
    v = os.environ.get("WPK_SITE_CONFIG")
    return (v or None) if v is not None else SITE_CONFIG


def _check_config(path, d):
    probs = [p for p in schema.validate_config(d) if p.level == "error"]
    if probs:
        raise ConfigError("%s: %s: %s" % (path, probs[0].field, probs[0].msg))


def _load_checked(path):
    got = load_toml(path)
    _check_config(path, got)
    return got


def _read_config(path, check=True):
    if not path or not os.path.exists(path):
        return {}
    try:
        if check:                       # checked once while the file is unchanged
            return fsutil.cached(path, _load_checked, "config")
        return load_toml(path)
    except (OSError, ValueError) as e:
        raise ConfigError("%s: %s" % (path, e)) from None


def merge_tables(base, over):
    """``over`` on ``base``, sub-tables key by key (copies; neither changes)."""
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge_tables(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


_MISSING = object()


def _dotted(d, key):
    for part in key.split("."):
        if not isinstance(d, dict) or part not in d:
            return _MISSING
        d = d[part]
    return d


def _set_dotted(d, key, v):
    *parts, last = key.split(".")
    for part in parts:
        if not isinstance(d.get(part), dict):
            d[part] = {}
        d = d[part]
    if v is _MISSING:
        d.pop(last, None)
    else:
        d[last] = copy.deepcopy(v)


def load_site_config():
    """The site's ``config.toml`` (validated); ``{}`` if there is none."""
    return _read_config(site_config_path())


def overridden_locks(h=None):
    """The ``[site] locked`` keys the user's ``config.toml`` sets to
    something else (the site's value is used)."""
    site = load_site_config()
    user = _read_config(os.path.join(h or home(), "config.toml"), check=False)
    return [k for k in (site.get("site") or {}).get("locked", [])
            if _dotted(user, k) is not _MISSING and _dotted(user, k) != _dotted(site, k)]


def load_config_file(h=None):
    """``config.toml`` as written (validated) over the site config (design
    E8.1), key by key; ``[site] locked`` keys keep the site's value (or stay
    unset). ``{}`` if there is neither."""
    site = load_site_config()
    path = os.path.join(h or home(), "config.toml")
    if not site:
        return _read_config(path)
    # The user's file is checked merged: it may set one key of a site's size.
    out = merge_tables(site, _read_config(path, check=False))
    for k in (site.get("site") or {}).get("locked", []):
        _set_dotted(out, k, _dotted(site, k))
    if "site" in site:
        out["site"] = copy.deepcopy(site["site"])
    else:
        out.pop("site", None)
    _check_config(path, out)
    return out


def load_config(h=None):
    """``config.toml`` merged over the defaults. A missing file is all defaults."""
    d = dict(schema.CONFIG_DEFAULTS)
    d.update(load_config_file(h))
    return d


def load_server_config(h=None):
    """The ``[server]`` table of ``config.toml`` over its defaults."""
    d = dict(schema.SERVER_DEFAULTS)
    d.update(load_config_file(h).get("server") or {})
    return d


def entry_path(name, h=None):
    return os.path.join(projects_dir(h), name + ".toml")


def entries(h=None):
    """Every readable registry entry, sorted by name. Broken ones are skipped."""
    out = []
    d = projects_dir(h)
    try:
        names = sorted(os.listdir(d))
    except FileNotFoundError:
        return out
    for n in names:
        if not n.endswith(".toml") or n.startswith("."):
            continue
        try:
            e = load_toml(os.path.join(d, n))
        except (OSError, ValueError):
            continue
        if not [p for p in schema.validate_registry_entry(e, n[:-5]) if p.level == "error"]:
            out.append(e)
    return out


def get(name, h=None):
    """The entry ``name``, as ``entries()`` has it: its own file, not all of them."""
    if not schema.is_name(name):
        return None
    try:
        e = load_toml(entry_path(name, h))
    except (OSError, ValueError):
        return None
    if [p for p in schema.validate_registry_entry(e, name) if p.level == "error"]:
        return None
    return e


def register(entry, h=None):
    """Write ``projects/<name>.toml`` atomically. Raises FileExistsError on a clash."""
    path = entry_path(entry["name"], h)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        raise FileExistsError(path)
    save_toml(path, entry)


LOCK_WAIT_S = 5.0
LOCK_STALE_S = 30.0


class EntryBusy(Exception):
    pass


def _lock_entry(name, h):
    """An ``O_EXCL`` lock file beside the entry; waits up to ``LOCK_WAIT_S``. A
    lock older than ``LOCK_STALE_S`` is from a writer that died, and is taken."""
    import time
    path = os.path.join(projects_dir(h), ".%s.lock" % name)
    deadline = time.monotonic() + LOCK_WAIT_S
    while True:
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.write(fd, b"%d\n" % os.getpid())
            os.close(fd)
            return path
        except FileExistsError:
            try:
                if time.time() - os.stat(path).st_mtime > LOCK_STALE_S:
                    os.unlink(path)
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() > deadline:
                raise EntryBusy("%s is locked by another writer" % path) from None
            time.sleep(0.01)


def update(name, fn, h=None):
    """Change ``projects/<name>.toml``: read it, ``fn(entry)`` (changes it in
    place; may return a value), validate, write. Under the entry's lock, so two
    writers (the board and the CLI) never lose each other's change. Returns
    ``fn``'s value. Raises LookupFailed, ConfigError (invalid result), EntryBusy."""
    path = entry_path(name, h)
    if not os.path.exists(path):
        raise LookupFailed("no registered project named %r" % (name,))
    lock = _lock_entry(name, h)
    try:
        try:
            e = load_toml(path)
        except (OSError, ValueError) as ex:
            raise ConfigError("%s: %s" % (path, ex)) from None
        import copy
        before = copy.deepcopy(e)
        got = fn(e)
        probs = [p for p in schema.validate_registry_entry(e, name) if p.level == "error"]
        if probs:
            raise ConfigError("%s: %s" % (probs[0].field, probs[0].msg))
        if e != before:
            save_toml(path, e)
        return got
    finally:
        try:
            os.unlink(lock)
        except FileNotFoundError:
            pass


def unregister(name, h=None):
    path = entry_path(name, h)
    os.unlink(path)
    fsutil.fsync_dir(os.path.dirname(path))


def find_packets(prefix, h=None):
    """[(entry, packet path)] for packets whose WPID starts with ``prefix``."""
    out = []
    for e in entries(h):
        pdir = layout.runs_dir(e["path"])
        try:
            names = os.listdir(pdir)
        except OSError:
            continue
        for n in sorted(names):
            if n.startswith(prefix) and schema.is_wpid(n):
                out.append((e, os.path.join(pdir, n)))
    return out


def resolve(target, h=None):
    """A packet directory from a path, a project name, or a (unique prefix of a) WPID."""
    p = os.path.abspath(target)
    if os.path.isfile(os.path.join(p, "status.md")):
        return p
    if p.endswith(".wp.md") and os.path.isfile(p):
        p = os.path.dirname(p)                  # a card: its packet folder
    if os.path.isfile(os.path.join(p, layout.DOT, "project.toml")):
        p = os.path.join(p, layout.DOT)         # a packet folder
    if os.path.isfile(os.path.join(p, "project.toml")):
        try:
            root = load_toml(os.path.join(p, "project.toml"))["root"]
        except (OSError, ValueError, KeyError) as e:
            raise LookupFailed("%s/project.toml: %s" % (target, e)) from None
        return layout.run_dir(p, root)
    if os.sep in target or target in (".", ".."):
        raise LookupFailed("%s is not a packet or project directory" % target)
    e = get(target, h)
    if e is not None:
        return layout.run_dir(e["path"], e["root"])
    t = target.lower()
    if len(t) >= 4 and all(c in "0123456789abcdef-" for c in t):
        hits = find_packets(t, h)
        if len(hits) == 1:
            return hits[0][1]
        if len(hits) > 1:
            raise LookupFailed("%s matches %d packets: %s" % (
                target, len(hits), ", ".join(os.path.basename(x[1]) for x in hits[:5])))
    raise LookupFailed("no packet, project or registered project named %r" % target)




# --- boards (docs/boards.md) ------------------------------------------------

DEFAULT_BOARD = "main"


class BoardError(Exception):
    pass


def boards_dir(h=None):
    return os.path.join(h or home(), "boards")


def boards(h=None):
    """Every board, ``main`` first and the rest by name: ``[{"name", "created"?, "title"?}]``."""
    out = [{"name": DEFAULT_BOARD}]
    d = boards_dir(h)
    try:
        names = sorted(os.listdir(d))
    except FileNotFoundError:
        return out
    for n in names:
        if not n.endswith(".toml") or n.startswith(".") or n[:-5] == DEFAULT_BOARD:
            continue
        try:
            b = load_toml(os.path.join(d, n))
        except (OSError, ValueError):
            continue
        if not [p for p in schema.validate_board(b, n[:-5]) if p.level == "error"]:
            out.append(b)
    return out


def board_of(entry, names=None):
    """The board a registry entry is on; ``main`` if it names none, or one not in ``names``."""
    b = entry.get("board") or DEFAULT_BOARD
    return b if names is None or b in names else DEFAULT_BOARD


def new_board(name, title=None, h=None):
    if not schema.is_name(name):
        raise BoardError("%r is not a board name; use [a-z0-9][a-z0-9_-]*" % (name,))
    path = os.path.join(boards_dir(h), name + ".toml")
    if name == DEFAULT_BOARD or os.path.exists(path):
        raise BoardError("there is already a board named %s" % name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    b = {"name": name, "created": schema.format_timestamp(clock.now())}
    if title:
        b["title"] = title
    save_toml(path, b)
    return b


def _set_board(e, board, h):
    def change(e):
        if board == DEFAULT_BOARD:
            e.pop("board", None)
        else:
            e["board"] = board
    update(e["name"], change, h)


def move(project, board, h=None):
    """Put a project on a board. Returns the board it was on."""
    e = get(project, h)
    if e is None:
        raise BoardError("no registered project named %r" % (project,))
    names = [b["name"] for b in boards(h)]
    if board not in names:
        raise BoardError("no board named %r" % (board,))
    was = board_of(e, names)
    if was != board:
        from . import lineage
        for x in [e] + lineage.inside(e, h, deep=True):     # what is kept in it goes along
            _set_board(x, board, h)
    return was


def delete_board(name, h=None):
    """Remove a board; its projects go to ``main``. Returns their names."""
    if name == DEFAULT_BOARD:
        raise BoardError("%s is the default board and cannot be deleted" % name)
    path = os.path.join(boards_dir(h), name + ".toml")
    if not os.path.exists(path):
        raise BoardError("no board named %r" % (name,))
    moved = [e for e in entries(h) if e.get("board") == name]
    for e in moved:
        _set_board(e, DEFAULT_BOARD, h)
    os.unlink(path)
    fsutil.fsync_dir(os.path.dirname(path))
    return [e["name"] for e in moved]


def board(name, h=None):
    """``boards/<name>.toml`` as written (``{"name": "main"}`` for main without
    one); None if there is no such board."""
    p = os.path.join(boards_dir(h), name + ".toml")
    try:
        return load_toml(p)
    except FileNotFoundError:
        return {"name": name} if name == DEFAULT_BOARD else None
    except (OSError, ValueError) as e:
        raise BoardError("%s: %s" % (p, e)) from None


BOARD_SETTABLE = ("title", "dir")


def set_board(name, changes, h=None):
    """Set top-level keys of ``boards/<name>.toml`` (``{key: value or None}``),
    line by line so its comments and ``[[watch]]`` tables stay as they are.
    Returns the keys that changed."""
    import re
    import tomli_w
    from .tomlio import tomllib
    bad = sorted(set(changes) - set(BOARD_SETTABLE))
    if bad:
        raise BoardError("a board's %s cannot be set here (only %s)" % (
            ", ".join(bad), ", ".join(BOARD_SETTABLE)))
    b = board(name, h)
    if b is None:
        raise BoardError("no board named %r" % (name,))
    p = os.path.join(boards_dir(h), name + ".toml")
    if not os.path.exists(p):                   # main, set for the first time
        os.makedirs(os.path.dirname(p), exist_ok=True)
        b = {"name": name, "created": schema.format_timestamp(clock.now())}
        save_toml(p, b)
    with open(p) as fp:
        lines = fp.read().splitlines()
    done = []
    for k, v in changes.items():
        if v == "":
            v = None
        if b.get(k) == v:
            continue
        top = next((i for i, ln in enumerate(lines) if ln.lstrip().startswith("[")), len(lines))
        rx = re.compile(r"^\s*%s\s*=" % re.escape(k))
        at = next((i for i in range(top) if rx.match(lines[i])), None)
        if v is None:
            if at is not None:
                del lines[at]
        elif at is not None:
            lines[at] = tomli_w.dumps({k: v}).strip()
        else:
            last = max([i for i in range(top) if lines[i].strip()] or [-1])
            lines.insert(last + 1, tomli_w.dumps({k: v}).strip())
        done.append(k)
    if not done:
        return []
    text = "\n".join(lines) + "\n"
    try:
        got = tomllib.loads(text)
    except ValueError:
        raise BoardError("could not edit %s safely: edit it by hand" % p) from None
    probs = [x for x in schema.validate_board(got, name) if x.level == "error"]
    if probs:
        raise BoardError("%s: %s" % (probs[0].field, probs[0].msg))
    fsutil.atomic_write(p, text)
    return done


# --- where new packets go (docs/agent-dispatch.md §3) --------------------------------

def _expand(p):
    return os.path.abspath(os.path.expanduser(os.path.expandvars(p)))


def packet_dir(board_name=None, name=None, h=None):
    """The folder a new packet ``name`` on ``board_name`` goes in, from the
    settings: the board's ``dir``, else ``[packets] root`` (``<root>/<board>/``,
    or ``<root>/`` with ``layout = "flat"``). None when neither is set. Without
    ``name``, the directory it goes in."""
    bn = board_name or DEFAULT_BOARD
    try:
        b = board(bn, h) or {}
    except BoardError:
        b = {}
    if b.get("dir"):
        d = _expand(b["dir"])
    else:
        try:
            pk = load_config_file(h).get("packets") or {}
        except ConfigError:
            pk = {}
        if not pk.get("root"):
            return None
        d = _expand(pk["root"])
        if pk.get("layout", "board") == "board":
            d = os.path.join(d, bn)
    return os.path.join(d, name) if name else d


# --- what the agent is told (docs/agent-dispatch.md §4) ------------------------------

def notes_path(board_name=None, h=None):
    """``$WPK_HOME/agent.md`` (no board), or ``boards/<board>.md``."""
    if board_name is None:
        return os.path.join(h or home(), "agent.md")
    return os.path.join(boards_dir(h), board_name + ".md")


def notes(board_name=None, h=None):
    """The text of those notes; "" if there are none."""
    try:
        with open(notes_path(board_name, h), encoding="utf-8") as fp:
            return fp.read()
    except (OSError, UnicodeDecodeError):
        return ""


def repos(board_name=None, h=None):
    """The ``[[repo]]`` entries an agent may name, the board's over the global
    ones by name, each with ``scope`` ("board" or "global")."""
    try:
        glob = load_config_file(h).get("repo") or []
    except ConfigError:
        glob = []
    out = {r["name"]: dict(r, scope="global") for r in glob if isinstance(r, dict)
           and r.get("name")}
    if board_name:
        try:
            b = board(board_name, h) or {}
        except BoardError:
            b = {}
        for r in b.get("repo") or []:
            if isinstance(r, dict) and r.get("name"):
                out[r["name"]] = dict(r, scope="board")
    return sorted(out.values(), key=lambda r: r["name"])


def repo(name, board_name=None, h=None):
    """The repo entry called ``name`` (or with ``name`` as an alias, any case)."""
    rs = repos(board_name, h)
    hit = next((r for r in rs if r["name"] == name), None)
    if hit is None:
        n = name.strip().lower()
        hits = [r for r in rs if n in [a.strip().lower() for a in r.get("aliases") or ()]]
        if len(hits) == 1:
            hit = hits[0]
    return hit
