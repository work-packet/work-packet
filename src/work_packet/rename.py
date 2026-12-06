"""Moving projects from ``<folder>/.work-packet`` to ``<folder>/.wpk``
(docs/wpk-rename-plan.md R3, R4). The home moves itself (``registry.home``).

wpkd calls ``pass_once`` at start and then every minute while any project is
left. A project moves only when idle: no live ``.lease`` under its runs (a
step on any host) and no process of ours on this host working inside it. The
move renames the folder and then brings along what names it by absolute path:
the registry entry, the clone's ``info/exclude``, the home's ``runs/<id>``
links, ``index.db`` rows and Claude Code's session folders on this host.
Records of what happened (blobs, logs, transcripts) keep their old paths.
"""

import glob
import logging
import os
import re

from . import layout, lease, registry

log = logging.getLogger(__name__)

PER_PASS = 8        # projects moved per pass, so a start never stalls


def pending(h=None):
    """Registry entries still at the old name."""
    return [e for e in registry.entries(h)
            if os.path.basename(os.path.normpath(e.get("path") or "")) == layout.OLD_DOT]


def new_path(old):
    return os.path.join(os.path.dirname(os.path.normpath(old)), layout.DOT)


# --- idle ---------------------------------------------------------------------

def _leased(proj):
    """A live ``.lease`` under the project's runs (and spawned children)."""
    runs = layout.runs_dir(proj)
    for p in glob.glob(os.path.join(runs, "*", ".lease")) + \
            glob.glob(os.path.join(runs, "*", "sub", "*", ".lease")):
        got = lease.read(p)
        if got is None:
            continue
        if not got or not lease.is_stale(got):      # unreadable counts as held
            return p
    return None


def our_cwds():
    """``[(pid, cwd)]`` for our processes on this host."""
    me = os.getuid()
    out = []
    for d in glob.glob("/proc/[0-9]*"):
        try:
            if os.stat(d).st_uid != me:
                continue
            out.append((int(os.path.basename(d)), os.readlink(os.path.join(d, "cwd"))))
        except (OSError, ValueError):
            continue
    return out


def busy(proj, cwds=None):
    """Why the project can't move now, or None."""
    held = _leased(proj)
    if held:
        return "a step holds %s" % os.path.relpath(held, proj)
    real = os.path.realpath(proj)
    pids = [pid for pid, cwd in (our_cwds() if cwds is None else cwds)
            if cwd == real or cwd.startswith(real + "/")]
    if pids:
        return "in use by pid %s" % ", ".join(map(str, pids[:5]))
    return None


# --- the move -----------------------------------------------------------------

def _git_dir(folder):
    """``info/exclude``'s git dir for a clone, without running git."""
    g = os.path.join(folder, ".git")
    if os.path.isdir(g):
        return g
    try:
        with open(g) as fp:                          # a worktree: "gitdir: <path>"
            line = fp.readline().strip()
    except OSError:
        return None
    if not line.startswith("gitdir:"):
        return None
    d = os.path.join(folder, line[len("gitdir:"):].strip())
    common = os.path.join(d, "commondir")
    try:
        with open(common) as fp:
            return os.path.normpath(os.path.join(d, fp.read().strip()))
    except OSError:
        return d


def _exclude(folder):
    """List ``/.wpk`` in the clone's ``info/exclude`` and drop ``.work-packet``."""
    g = _git_dir(folder)
    if g is None:
        return
    p = os.path.join(g, "info", "exclude")
    try:
        with open(p) as fp:
            lines = fp.read().splitlines()
    except FileNotFoundError:
        lines = []
    keep = [ln for ln in lines if ln.strip().strip("/") != layout.OLD_DOT]
    if not any(ln.strip().strip("/") == layout.DOT for ln in keep):
        keep.append("/" + layout.DOT)
    if keep != lines:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fp:
            fp.write("".join(ln + "\n" for ln in keep))


def _relink_runs(old, new, h):
    """The home's ``runs/<id>`` links that point into ``old``."""
    n = 0
    for link in glob.glob(os.path.join(registry.home() if h is None else h, "runs", "*")):
        try:
            t = os.readlink(link)
        except OSError:
            continue
        if t == old or t.startswith(old + "/"):
            tmp = link + ".wpk-relink"
            try:
                os.symlink(new + t[len(old):], tmp)
                os.replace(tmp, link)
                n += 1
            except OSError:
                log.warning("cannot re-point %s", link, exc_info=True)
    return n


def _reindex(old, new, h):
    """Cards under ``old`` in index.db: change the path, keep the row."""
    from . import index
    try:
        con = index.connect(h)
    except Exception:                       # noqa: BLE001  not the state host: it rebuilds
        return 0
    try:
        with con:
            rows = con.execute("SELECT id, path FROM card WHERE substr(path, 1, ?) = ?",
                               (len(old) + 1, old + "/")).fetchall()
            for cid, p in rows:
                con.execute("UPDATE card SET path = ? WHERE id = ?", (new + p[len(old):], cid))
        return len(rows)
    finally:
        con.close()


def claude_projects(env=None):
    from .ide_sessions import claude_dir
    return os.path.join(claude_dir(env if env is not None else os.environ), "projects")


def slug(cwd):
    """Claude Code's folder name for a working directory."""
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def _move_sessions(old, new, env=None):
    """Claude Code's folders for runs under ``old``, renamed for ``new``."""
    base = claude_projects(env)
    pre_old, pre_new = slug(old), slug(new)
    n = 0
    try:
        names = os.listdir(base)
    except OSError:
        return 0
    for name in names:
        if name == pre_old or name.startswith(pre_old + "-"):
            dst = os.path.join(base, pre_new + name[len(pre_old):])
            if os.path.lexists(dst):
                continue
            try:
                os.rename(os.path.join(base, name), dst)
                n += 1
            except OSError:
                log.warning("cannot move Claude sessions %s", name, exc_info=True)
    return n


def session_dir_for(cwd, env=None):
    """Before Claude Code resumes in ``cwd``: if its folder is missing but the
    one for the old name (``.work-packet`` for ``.wpk``) is there, rename it
    (R4: other hosts' ``~/.claude``, or anything the move missed)."""
    seg = "/%s/" % layout.DOT
    if seg not in cwd + "/":
        return False
    base = claude_projects(env)
    dst = os.path.join(base, slug(cwd))
    if os.path.lexists(dst):
        return False
    i = (cwd + "/").rindex(seg)
    old = cwd[:i] + "/" + layout.OLD_DOT + cwd[i + len(seg) - 1:]
    src = os.path.join(base, slug(old))
    if not os.path.isdir(src):
        return False
    try:
        os.rename(src, dst)
    except OSError:
        return False
    return True


def move(entry, h=None, cwds=None):
    """Move one project; returns what happened (a short message). Raises
    nothing: a failure is reported and the project is left at its old name."""
    name, old = entry["name"], os.path.normpath(entry["path"])
    new = new_path(old)
    folder = os.path.dirname(old)
    if os.path.lexists(old):
        if os.path.lexists(new):
            return "skipped: both %s and %s exist" % (layout.OLD_DOT, layout.DOT)
        why = busy(old, cwds)
        if why:
            return "waiting: " + why
    elif not os.path.isdir(new):
        return "skipped: %s is gone" % old

    def fn(e):
        if os.path.normpath(e.get("path") or "") != old:
            return "skipped: the entry changed"
        if os.path.lexists(old):
            why = _leased(old)                    # again, just before: a step may have started
            if why:
                return "waiting: a step holds %s" % os.path.relpath(why, old)
            _exclude(folder)
            os.rename(old, new)
        e["path"] = new
        return None

    try:
        got = registry.update(name, fn, h)
    except Exception as ex:                 # noqa: BLE001  report, leave it for next time
        return "failed: %s" % ex
    if got:
        return got
    try:
        _exclude(folder)
    except OSError:
        log.warning("info/exclude of %s", folder, exc_info=True)
    links = _relink_runs(old, new, h)
    cards = _reindex(old, new, h)
    sessions = _move_sessions(old, new)
    return "moved (%d run links, %d cards, %d session folders)" % (links, cards, sessions)


def rewrite_config(h=None):
    """``config.toml`` text naming the old home (``[sched] node_env``): once,
    by the state host. Returns True if it changed."""
    from . import fsutil
    p = os.path.join(h or registry.home(), "config.toml")
    try:
        with open(p) as fp:
            s = fp.read()
    except OSError:
        return False
    t = s
    for pre in ("$HOME/", "${HOME}/", "~/"):
        t = t.replace(pre + layout.OLD_DOT, pre + layout.DOT)
    if t == s:
        return False
    fsutil.atomic_write(p, t)
    return True


def pass_once(h=None, limit=PER_PASS):
    """Move up to ``limit`` idle projects. Returns ``{name: message}`` and the
    number still at the old name afterwards."""
    if not registry.is_state_host(h):
        return {}, 0
    if rewrite_config(h):
        log.info("config.toml: %s -> %s", layout.OLD_DOT, layout.DOT)
    done = {}
    left = pending(h)
    cwds = our_cwds() if left else []
    moved = 0
    for e in left:
        if limit and moved >= limit:
            break
        done[e["name"]] = got = move(e, h, cwds)
        moved += got.startswith("moved")
    return done, len([e for e in pending(h) if _movable(e)])


def _movable(e):
    """Still worth a pass: the old folder exists, or the move was cut short. An
    entry whose folder is gone (archived) is left to ``wpk check``."""
    old = os.path.normpath(e["path"])
    return os.path.lexists(old) or os.path.isdir(new_path(old))
