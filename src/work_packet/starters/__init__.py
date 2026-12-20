"""Starters: ways to make a new packet (docs/starters-v1.md).

A *starter* turns what you chose (``values``) into a *recipe*, a plain
dict; ``make`` carries any recipe out the same way. Built-in starters are in
``builtin``; more come from the entry-point group ``work_packet.starters``
(each entry point a Starter subclass).
"""

import contextlib
import copy as _copy
import json
import os
import shutil
import subprocess
import time

from .. import layout

RECIPE_KEYS = ("name", "dir", "folder", "clone", "objective", "inputs", "copy", "origin",
               "model", "harness", "extra", "hold", "from", "board", "deliver")
CLONE_KEYS = ("url", "ref", "branch", "share", "tool")
CLONE_TOOLS = ("ivpm", "git")         # dash-create-progress-design.md: ivpm, the default
DELIVER = ("push", "draft-pr", "pr")   # docs/agent-dispatch.md §5.4


class StartError(Exception):
    pass


class Field:
    """One thing a starter asks for. ``kind``: text, textarea, repo, issue, project;
    a template's parameter may also be int, bool (``default``: checked) or choice
    (``choices``)."""

    def __init__(self, key, label, kind="text", required=False, help="", placeholder="",
                 choices=(), default=None):
        self.key, self.label, self.kind = key, label, kind
        self.required, self.help, self.placeholder = required, help, placeholder
        self.choices, self.default = tuple(choices), default

    def as_dict(self):
        return dict(self.__dict__)


# Asked by every starter, before its own fields.
COMMON = (
    Field("name", "Name", placeholder="from what you pick, if empty",
          help="Lower case, digits, - and _. The packet folder is <directory>/<name>."),
    Field("dir", "In directory", placeholder="the board's packet directory",
          help="Empty: the board's dir, else [packets] root (Settings)."),
)
# Asked by every starter, after its own fields.
TAIL = (
    Field("objective", "Objective", "textarea",
          help="The first instruction. Empty: you write it in Compose."),
    Field("from", "Copy the setup of", "project",
          help="Its limits, permissions, inputs and smoke tests; its one repo if nothing "
               "else is cloned."),
)


class Starter:
    name = ""
    title = ""
    help = ""
    fields = ()

    def all_fields(self):
        return list(COMMON) + list(self.fields) + list(TAIL)

    def search(self, key, query, values, h=None):
        """Choices for browsing field ``key``: [{value, label, detail}]."""
        return []

    def recipe(self, values, h=None):
        """The recipe for ``values`` (a dict of field values). Raises StartError."""
        raise NotImplementedError

    def base(self, values):
        """The recipe keys every starter fills the same way."""
        r = {k: values[k] for k in ("name", "dir", "objective", "from", "model", "harness",
                                    "board") if values.get(k)}
        if "hold" in values:
            r["hold"] = values["hold"] not in (False, "", "0", "no", "false")
        return r


# --- the registry -----------------------------------------------------------------

_REGISTRY = {}
_loaded = []


def register(cls):
    _REGISTRY[cls.name] = cls
    return cls


def _load():
    if _loaded:
        return
    _loaded.append(True)
    from . import builtin            # noqa: F401  (registers)
    from .. import plugins
    for p in plugins.load("work_packet.starters"):
        if not p.enabled:
            continue
        try:
            if p.error is not None:
                raise RuntimeError(p.error)
            register(p.obj)
            _from_plugins.append(p.obj.name)
        except Exception as e:        # noqa: BLE001  a broken plugin must not break New task
            _broken[p.name] = str(e)


_broken = {}
_from_plugins = []


def _reset():
    """Forget the entry-point starters (tests); the built-ins stay."""
    from .. import plugins
    plugins._reset()
    for n in _from_plugins:
        _REGISTRY.pop(n, None)
    _from_plugins.clear()
    _broken.clear()
    _loaded.clear()


def names():
    _load()
    return list(_REGISTRY)


def get(name):
    _load()
    if name not in _REGISTRY:
        raise StartError("no starter %r; there are: %s" % (name, ", ".join(_REGISTRY)))
    return _REGISTRY[name]()


def broken():
    """Entry-point starters that failed to load: {name: error}."""
    _load()
    return dict(_broken)


# --- the maker ----------------------------------------------------------------------

def check(recipe):
    """The recipe, normalized; raises StartError on a malformed one."""
    if not isinstance(recipe, dict):
        raise StartError("a recipe is a JSON object")
    bad = sorted(set(recipe) - set(RECIPE_KEYS))
    if bad:
        raise StartError("unknown recipe keys: %s" % ", ".join(bad))
    r = _copy.deepcopy(recipe)
    if not r.get("name"):
        raise StartError("the recipe has no name")
    c = r.get("clone")
    if c is not None:
        if isinstance(c, str):
            c = r["clone"] = {"url": c}
        if not isinstance(c, dict) or not c.get("url"):
            raise StartError("clone: needs a url")
        bad = sorted(set(c) - set(CLONE_KEYS))
        if bad:
            raise StartError("unknown clone keys: %s" % ", ".join(bad))
        if c.get("tool") and c["tool"] not in CLONE_TOOLS:
            raise StartError("clone: tool is one of %s" % ", ".join(CLONE_TOOLS))
    for i in r.get("inputs") or []:
        if not (isinstance(i, dict) and i.get("name") and isinstance(i.get("text"), str)) \
                or os.path.basename(i["name"]) != i["name"] or i["name"].startswith("."):
            raise StartError("inputs: each needs a plain file name and text")
    cp = r.get("copy")
    if isinstance(cp, str):
        cp = [x.strip() for x in cp.split(",") if x.strip()]
    if cp is not None:
        if not isinstance(cp, list) or not all(isinstance(x, str) and x for x in cp):
            raise StartError("copy: a list of paths")
        r["copy"] = [os.path.abspath(os.path.expanduser(x)) for x in cp]
        if not r["copy"]:
            del r["copy"]
    if r.get("origin") is not None and not isinstance(r["origin"], dict):
        raise StartError("origin: a table")
    d = r.get("deliver")
    if isinstance(d, str):
        d = r["deliver"] = {"do": d}
    if d is not None:
        if not isinstance(d, dict) or set(d) - {"do", "gate"}:
            raise StartError("deliver: push, draft-pr or pr, or a table {do, gate}")
        if d.get("do") in (None, "", "none", "off"):
            del r["deliver"]
        elif d["do"] not in DELIVER:
            raise StartError("deliver: one of %s (or none)" % ", ".join(DELIVER))
        elif "gate" in d and not (isinstance(d["gate"], str) and d["gate"].strip()):
            raise StartError("deliver: gate is a command")
    r.setdefault("hold", True)
    return r


def folder_of(r, h=None):
    """The packet's folder: ``folder``; else ``<dir>/<name>``; else where the
    settings put the board's packets (registry.packet_dir); else ``./<name>``."""
    if r.get("folder"):
        return os.path.abspath(os.path.expanduser(r["folder"]))
    if not r.get("dir"):
        from .. import registry
        d = registry.packet_dir(r.get("board"), r["name"], h)
        if d:
            return d
    return os.path.abspath(os.path.join(os.path.expanduser(r.get("dir") or "."), r["name"]))


def placed(r, h=None):
    """Whether ``r``'s folder was chosen (``folder``, ``dir``, or the settings),
    not just ``./<name>``."""
    from .. import registry
    return bool(r.get("folder") or r.get("dir")
                or registry.packet_dir(r.get("board"), r["name"], h))


def _setup_copy(r, h):
    """``from``: (the copied project.toml keys, the repo to clone if the recipe has none)."""
    from .. import archived, project, setup
    copy = None
    if r.get("from"):
        se = archived.get(r["from"], h)
        if se is None:
            raise StartError("no registered project named %r" % r["from"])
        copy = setup.copy_setup(project.load_project(se["path"]), r["name"], se["path"])
    try:
        copy, repo = setup.packet_clone(copy, (r.get("clone") or {}).get("url"))
    except setup.SetupError as e:
        raise StartError(str(e)) from None
    clone = r.get("clone")
    if clone is None and repo is not None:
        clone = {"url": repo["from"], "share": repo.get("share", [])}
    return copy, clone


def _extra(r, copy, h):
    from .. import harness as harness_mod, registry
    extra = dict(copy or {})
    extra.update(r.get("extra") or {})
    hn = r.get("harness")
    if hn:
        if hn not in harness_mod.names():
            raise StartError("no harness %r; there are: %s" % (hn, ", ".join(
                harness_mod.names())))
        if hn != registry.load_config(h)["harness"]:
            extra["harness"] = hn
    if r.get("origin"):
        extra["origin"] = {k: v for k, v in r["origin"].items()
                           if isinstance(v, (str, int)) and v != ""}
    if r.get("deliver"):
        d = dict(r["deliver"])
        if (r.get("clone") or {}).get("ref"):
            d.setdefault("base", r["clone"]["ref"])
        extra["deliver"] = d
    return extra


def _deliver_check(r, folder, clone):
    """Refuse a delivery that cannot happen, before anything is made."""
    d = r.get("deliver")
    if not d:
        return None
    if clone:
        if not clone.get("branch"):
            raise StartError("deliver: needs a branch of its own (branch=): the base "
                             "branch is never pushed")
        branch = clone["branch"]
    else:
        if not os.path.isdir(os.path.join(folder, ".git")):
            raise StartError("deliver: %s is not a git clone, so there is nothing to push"
                             % folder)
        branch = subprocess.run(["git", "-C", folder, "rev-parse", "--abbrev-ref", "HEAD"],
                                capture_output=True, text=True).stdout.strip() or "?"
    if d["do"] != "push" and not ((r.get("origin") or {}).get("forge")
                                  and (r.get("origin") or {}).get("repo")):
        raise StartError("deliver: %s needs a repo on a configured forge; use push" % d["do"])
    what = {"push": "push %s to origin", "draft-pr": "push %s and open a draft pull request",
            "pr": "push %s and open a pull request"}[d["do"]] % branch
    return "on completion: %s%s" % (what, " if `%s` passes" % d["gate"] if d.get("gate")
                                    else "")


def preview(recipe, h=None):
    """What ``make`` would do, as lines; raises StartError if it would refuse."""
    from .. import project
    r = check(recipe)
    folder = folder_of(r, h)
    copy, clone = _setup_copy(r, h)
    _extra(r, copy, h)
    try:
        project.new(r["name"], None, path=folder, packet=True, dry_run=True, h=h)
    except project.ProjectError as e:
        raise StartError(str(e)) from None
    from .. import registry
    if r.get("board") and r["board"] not in [b["name"] for b in registry.boards(h)]:
        raise StartError("board: there is no board named %s" % r["board"])
    out = ["packet %s in %s%s" % (r["name"], folder, ", on board %s" % r["board"]
                                  if r.get("board") else "")]
    if clone:
        if os.path.lexists(folder) and os.listdir(folder):
            raise StartError("%s exists and is not empty: it cannot be cloned into" % folder)
        tool, why = clone_tool(clone, h)
        out.append("clone %s%s with %s%s" % (clone["url"], " at %s" % clone["ref"]
                                             if clone.get("ref") else "", tool,
                                             " (%s)" % why if why else ""))
        if clone.get("branch"):
            out.append("on branch %s" % clone["branch"])
    elif os.path.isdir(folder):
        out.append("works in the folder as it is")
    for i in r.get("inputs") or []:
        out.append("input state/%s (%d lines)" % (i["name"], i["text"].count("\n") + 1))
    for src, dst in _copies(r, folder):
        out.append("copy %s to %s" % (src, dst))
    if r.get("origin"):
        o = r["origin"]
        if o.get("kind") != "template":
            out.append("from %s" % (o.get("url") or o.get("title") or o.get("kind")))
        if o.get("template"):
            out.append("from template %s" % o["template"])
    dl = _deliver_check(r, folder, clone)
    if dl:
        out.append(dl)
    if r.get("objective"):
        out.append("objective: %s" % r["objective"].strip().splitlines()[0][:100])
    out.append("held for setup: hand it off in Compose" if r["hold"] or not r.get("objective")
               else "runnable: the runner starts it")
    return out


def _git(folder, *args):
    res = subprocess.run(["git", "-C", folder] + list(args), capture_output=True, text=True)
    if res.returncode:
        raise StartError("git %s: %s" % (" ".join(args), (res.stderr or res.stdout).strip()))
    return res.stdout.strip()


def _on_origin(folder, branch):
    return subprocess.run(["git", "-C", folder, "rev-parse", "-q", "--verify",
                           "refs/remotes/origin/" + branch], capture_output=True).returncode == 0


def _branch(folder, ref, branch):
    if ref:
        _git(folder, "checkout", "-q", ref)
    if not branch:
        return
    if _on_origin(folder, branch):     # started before: carry on with it
        _git(folder, "switch", "-q", branch)
    else:
        _git(folder, "switch", "-q", "-c", branch)


def clone_tool(clone, h=None):
    """What clones ``clone`` (dash-create-progress-design.md): its ``tool``, else
    the config's ``clone_tool``. Returns (tool, why another than asked, or None)."""
    from .. import registry, setup
    want = clone.get("tool")
    if not want:
        try:
            want = registry.load_config(h).get("clone_tool") or "ivpm"
        except registry.ConfigError:
            want = "ivpm"
    if want == "ivpm":
        if clone.get("share"):
            return "git", "it shares directories, which ivpm clone cannot yet"
        if setup.ivpm_exe() is None:
            return "git", "ivpm is not installed"
    return want, None


def _remote_head(url, branch):
    """Whether ``url`` has branch ``branch``; None if it cannot be asked."""
    p = os.path.expanduser(url)
    try:
        res = subprocess.run(["git", "ls-remote", "--exit-code", "--heads",
                              p if os.path.exists(p) else url, "refs/heads/" + branch],
                             capture_output=True, text=True, timeout=60,
                             env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {0: True, 2: False}.get(res.returncode)


class _Report:
    """``make``'s progress (dash-create-progress-design.md): ``progress`` gets
    each event, a dict: ``{"k": "step", id, label, state: run|ok|fail|skip,
    secs, note}``, ``{"k": "line", step, text}`` for what a command printed,
    and the events of ``progress.IvpmTranscript`` and git's progress with the
    ``step`` they came in."""

    def __init__(self, progress):
        self.progress, self.cur, self.t0 = progress, None, 0.0
        self.failed = None            # the step that failed, if one did

    def emit(self, **ev):
        if self.progress is not None:
            self.progress(ev)

    def begin(self, sid, label):
        self.cur, self.t0 = sid, time.monotonic()
        self.emit(k="step", id=sid, label=label, state="run")

    def finish(self, state, **kw):
        if self.cur is not None:
            if state == "fail":
                self.failed = self.cur
            self.emit(k="step", id=self.cur, state=state,
                      secs=round(time.monotonic() - self.t0, 1), **kw)
            self.cur = None

    def skip(self, sid, label, note):
        self.emit(k="step", id=sid, label=label, state="skip", note=note)

    @contextlib.contextmanager
    def step(self, sid, label):
        self.begin(sid, label)
        try:
            yield
        except BaseException as e:
            self.finish("fail", note=str(e).strip().splitlines()[0][:300] if str(e) else "")
            raise
        self.finish("ok")

    def lines(self, ivpm_root=False):
        """An ``on_line`` for ``run_streamed``: the raw lines, git's progress,
        and IVPM's transcript read (``ivpm_root``: the folder ``ivpm clone``
        clones, False for no IVPM)."""
        from .. import progress as pg
        t = pg.IvpmTranscript(ivpm_root or None) if ivpm_root is not False else None

        def on_line(text, final):
            if self.progress is None:
                return
            if final:
                self.emit(k="line", step=self.cur, text=text)
            if t is None:
                g = pg.git_progress(text)
                if g:
                    self.emit(k="git", step=self.cur, pkg=None, **g)
                return
            for ev in t.feed(text, final):
                self.emit(step=self.cur, **ev)
                if ev["k"] == "pkg" and ev["name"] == pg.ROOT and self.cur == "clone":
                    if ev["state"] == "ok":   # `ivpm clone`: on to the dependencies
                        self.finish("ok")
                        self.begin("deps", "Dependencies (ivpm)")
        return on_line


def _clone(rep, folder, clone, h):
    """Clone, check out, and fetch the dependencies, with steps."""
    from .. import setup
    url, ref, branch = clone["url"], clone.get("ref"), clone.get("branch")
    tool, why = clone_tool(clone, h)
    existing = None
    if tool == "ivpm" and ref and branch:
        existing = _remote_head(url, branch)
        if existing is None:
            tool, why = "git", "could not ask %s for branch %s" % (url, branch)
    if why:
        rep.emit(k="note", text="cloning with %s: %s" % (tool, why))
    if rep.progress is not None and (tool == "ivpm" or setup.ivpm_exe()):
        rep.emit(k="tool", name="ivpm", version=setup.ivpm_version())
    if tool == "git":
        with rep.step("clone", "Clone %s" % url):
            setup.clone_packet({"name": "", "from": url, "share": clone.get("share") or []},
                               folder, rep.lines())
        if ref or branch:
            with rep.step("branch", "Check out %s" % (branch or ref)):
                _branch(folder, ref, branch)
        if setup.ivpm_wanted(folder):
            with rep.step("deps", "Dependencies (ivpm update)"):
                setup.ivpm_update(folder, rep.lines(ivpm_root=None))
        else:
            rep.skip("deps", "Dependencies", "no ivpm.yaml" if not os.path.isfile(
                os.path.join(folder, "ivpm.yaml")) else "packages/ is shared")
        return
    if branch and (not ref or existing):
        args = ["-b", branch]           # the branch's own dependencies
    else:
        args = ["-r", ref] if ref else []
    rep.begin("clone", "Clone %s (ivpm clone)" % url)
    try:
        setup.ivpm_clone(url, folder, args, rep.lines(ivpm_root=folder))
    except BaseException as e:
        rep.finish("fail", note=str(e).strip().splitlines()[0][:300] if str(e) else "")
        raise
    if rep.cur == "deps" and not os.path.isfile(os.path.join(folder, "ivpm.yaml")):
        rep.finish("skip", note="no ivpm.yaml")
    rep.finish("ok")
    after = []
    if ref and args[:1] == ["-r"] and _on_origin(folder, ref):
        after.append(("switch", "-q", ref))      # as `git checkout <branch>` leaves it
    if branch and args[:1] != ["-b"]:
        after.append(("switch", "-q", "-c", branch))   # at ref: its dependencies hold
    if after:
        with rep.step("branch", "Check out %s" % (branch or ref)):
            for a in after:
                _git(folder, *a)


FAILURE_INPUT = "setup-failure.md"


def make(recipe, h=None, progress=None, keep_failed=False):
    """Make the packet. Returns the project Plan. Nothing is left on a failure:
    a clone made here is removed. ``progress`` gets each step and what its
    commands print, as events (``_Report``).

    ``keep_failed``: when the repo cloned but its dependencies failed (the
    ``deps`` step), keep the clone and make the packet anyway, held, with
    ``origin.setup_failed = "deps"`` (and ``setup_error``) and the error as the
    input ``setup-failure.md``, so you can open it and fix it by hand
    (docs/clone-recovery-plan.md). ``setup_failure(plan)`` says so."""
    from .. import fsutil, project, registry, setup
    from ..packet import Packet
    preview(recipe, h)                # every refusal before anything is made
    r = check(recipe)
    folder = folder_of(r, h)
    copy, clone = _setup_copy(r, h)
    extra = _extra(r, copy, h)
    rep = _Report(progress)
    made = failure = None
    try:
        if clone:
            made = "new" if not os.path.lexists(folder) else "empty"
            try:
                _clone(rep, folder, clone, h)
            except setup.SetupError as e:
                if not (keep_failed and rep.failed == "deps"
                        and os.path.isfile(os.path.join(folder, "ivpm.yaml"))):
                    raise
                failure = _kept_failure(str(e))
                rep.emit(k="kept", folder=folder, step="deps")
            extra["origin"] = dict(extra.get("origin") or {}, made="new")
            if failure:
                extra["origin"].update(setup_failed="deps", setup_error=failure["error"])
        with rep.step("files", "Packet files"):
            obj = r.get("objective") or None
            held = r["hold"] or not obj or bool(failure)
            plan = project.new(r["name"], None if held else obj, path=folder,
                               model=r.get("model"), extra=extra, packet=True, h=h)
            if held and obj:
                text = obj if obj.endswith("\n") else obj + "\n"
                fsutil.atomic_write(os.path.join(plan.path, "prompt.md"), text)
            root = Packet(layout.run_dir(plan.path, plan.root))
            for i in r.get("inputs") or []:
                fsutil.atomic_write(os.path.join(root.state_dir, i["name"]), i["text"])
            if failure:
                fsutil.atomic_write(os.path.join(root.state_dir, FAILURE_INPUT),
                                    failure["text"])
            for src, dst in _copies(r, folder):
                if os.path.isdir(src):
                    shutil.copytree(src, dst, symlinks=True)
                else:
                    shutil.copy2(src, dst)
        if r.get("board"):
            with rep.step("board", "Board %s" % r["board"]):
                registry.move(plan.name, r["board"], h)
    except (project.ProjectError, registry.BoardError, setup.SetupError, StartError,
            OSError) as e:
        _undo(folder, made, rep)
        raise StartError(str(e)) from None
    except BaseException:
        _undo(folder, made, rep)
        raise
    return plan


def _kept_failure(msg, tail=60):
    """The error of a dependency fetch that failed, kept with the packet."""
    lines = msg.strip().splitlines()
    head, body = (lines[0], lines[1:]) if lines else ("dependencies failed", [])
    body = body[-tail:]
    text = ("# Setup failed: the dependencies were not all fetched\n\n"
            "The repo was cloned, but fetching its dependencies (ivpm) failed. The\n"
            "clone was kept so the workspace can be fixed by hand: find what failed\n"
            "below, fix it (the dependency's URL or access, a branch, ivpm.yaml), and\n"
            "run `ivpm update` in the packet folder until it completes. The packet is\n"
            "held until you release it.\n\n"
            "    %s\n\n```\n%s\n```\n" % (head, "\n".join(body)))
    errs = [ln.strip() for ln in body if "error" in ln.lower()] or \
        [ln.strip() for ln in body if ln.strip()]
    return {"error": (errs[-1] if errs else head)[:500], "text": text}


def setup_failure(proj):
    """``{"failed": step, "error": text}`` if the packet at ``proj`` (a folder,
    or a Plan) was kept after its setup failed (``make(keep_failed=True)``),
    else None."""
    from .. import project
    try:
        d = project.load_project(getattr(proj, "path", proj))
    except project.ProjectError:
        return None
    o = d.get("origin") or {}
    if not o.get("setup_failed"):
        return None
    return {"failed": o["setup_failed"], "error": o.get("setup_error", "")}


def _copies(r, folder):
    """``[(source, destination)]`` for the recipe's ``copy``: each file or
    directory goes into the packet folder by its own name. Raises StartError
    for a source that is missing or a destination that exists."""
    out, seen = [], set()
    for src in r.get("copy") or []:
        if not os.path.exists(src):
            raise StartError("copy: %s: no such file or directory" % src)
        name = os.path.basename(src.rstrip(os.sep))
        if not name or name == layout.DOT or name in seen:
            raise StartError("copy: %s: cannot be copied in by that name" % src)
        seen.add(name)
        dst = os.path.join(folder, name)
        if os.path.lexists(dst):
            raise StartError("copy: %s exists already" % dst)
        out.append((src, dst))
    return out


def _undo(folder, made, rep=None):
    if made:                          # only what this make cloned
        shutil.rmtree(folder, ignore_errors=True)
        if made == "empty":
            os.makedirs(folder, exist_ok=True)
        if rep is not None:
            rep.emit(k="undo", folder=folder)


def from_values(starter, values, h=None):
    """The recipe a starter makes from ``values``; ``name`` and ``dir`` filled."""
    s = get(starter) if isinstance(starter, str) else starter
    vals = {k: (v.strip() if isinstance(v, str) and k != "objective" else v)
            for k, v in values.items()}
    for f in s.all_fields():
        if f.required and not vals.get(f.key):
            raise StartError("%s: required" % f.label)
    r = s.recipe(vals, h)
    for k in ("name", "dir", "objective", "from", "model", "harness"):
        if vals.get(k):
            r[k] = vals[k]            # what you typed wins over what the starter suggests
    if vals.get("inputs"):
        r["inputs"] = (r.get("inputs") or []) + read_inputs(vals["inputs"])
    if vals.get("copy"):
        r["copy"] = vals["copy"]
    if vals.get("deliver"):
        r["deliver"] = {"do": vals["deliver"]}
        if vals.get("gate"):
            r["deliver"]["gate"] = vals["gate"]
    return check(r)


def read_inputs(given):
    """Inputs as given (a list, or comma-separated paths): each a path, read
    now, or ``{"name", "text"}``. Returns ``[{"name", "text"}]``."""
    if isinstance(given, str):
        given = [x.strip() for x in given.split(",") if x.strip()]
    if not isinstance(given, list):
        raise StartError("inputs: a list of files, or {name, text}")
    out = []
    for i in given:
        if isinstance(i, dict):
            out.append(i)
            continue
        if not isinstance(i, str):
            raise StartError("inputs: a list of files, or {name, text}")
        p = os.path.expanduser(i)
        try:
            with open(p, encoding="utf-8") as fp:
                out.append({"name": os.path.basename(p), "text": fp.read()})
        except (OSError, UnicodeDecodeError) as e:
            raise StartError("inputs: %s: %s" % (i, e)) from None
    return out


def dumps(recipe):
    return json.dumps(recipe, indent=2, sort_keys=True)


def dispatched(wpids, h=None):
    """The packets made from a session in one of ``wpids`` (their ``[origin] by``,
    docs/agent-dispatch.md §5.2): ``[{name, state, batch, deliver}]``, by name."""
    from .. import deliver, pr, registry
    from ..tomlio import load_toml
    want = {"packet:%s" % w for w in wpids}
    out = []
    for e in registry.entries(h):
        try:
            o = load_toml(os.path.join(e["path"], "project.toml")).get("origin") or {}
        except (OSError, ValueError):
            continue
        if o.get("by") in want:
            b = deliver.badge(e)
            out.append({"name": e["name"], "state": pr.state(e) or "?",
                        "batch": o.get("batch") or "", "board": registry.board_of(e),
                        "deliver": b["text"] if b else ""})
    return sorted(out, key=lambda x: x["name"])
