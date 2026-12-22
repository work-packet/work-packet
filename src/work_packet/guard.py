"""The push guard: agents do not push to a branch with an open pull request in
the repos you list (docs/sub-packets.md §5).

``$WPK_HOME/guard.toml`` names them; without it nothing is guarded::

    [[repo]]
    upstream = "verilator/verilator"        # where the pull requests are
    forks = ["mballance/verilator"]         # where their branches are

Refused: a push to ``upstream``; a push to a fork's branch that has an open
pull request there (drafts too); opening, reopening, readying, merging or
updating a pull request on ``upstream``; and any of these when the lookup
fails. Everything else passes.

Asked from three places: the Bash hook (``command``; steps through
``bghook.py``, your own sessions through ``python guard.py hook``), a git
``pre-push`` hook in clones of these repos (``pre_push``, set up by ``wpk guard
install``), and wpk's own pushes (``check_push``, ``check_pull``). Only agents are
held: your own terminal is not. ``wpk guard allow`` lets one through.

Run by path as a hook on every Bash call, so it imports little until a command
mentions a push or ``gh``.
"""

import json
import os
import re
import shlex
import subprocess
import sys

FILE = "guard.toml"
GRANT_S = 3600
LOOKUP_S = 20
# What the agents' harnesses (and wpk's steps) put in a command's environment.
AGENT_ENV = ("CLAUDECODE", "AI_AGENT", "WPK_STEP", "CODEX_CI", "CODEX_THREAD_ID",
             "CODEX_SANDBOX")


class Refused(Exception):
    """The push or pull request may not go ahead; the text says why."""


def is_agent(env=None):
    env = os.environ if env is None else env
    return any(env.get(k) for k in AGENT_ENV)


# --- the rules ---------------------------------------------------------------------

def _home(h=None):
    if h:
        return h
    from work_packet import registry
    return registry.home()


def rules(h=None):
    """``[{upstream, forks}]``, names in lower case. Raises Refused if the file is
    there but cannot be read: a broken rule must not open the gate."""
    path = os.path.join(_home(h), FILE)
    try:
        with open(path, "rb") as fp:
            raw = fp.read()
    except FileNotFoundError:
        return []
    except OSError as e:
        raise Refused("cannot read %s: %s" % (path, e)) from None
    try:
        from work_packet.tomlio import tomllib
    except ImportError:
        import tomllib
    try:
        out = [{"upstream": r["upstream"].lower(), "forks": [f.lower() for f in r["forks"]]}
               for r in tomllib.loads(raw.decode("utf-8")).get("repo", [])]
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise Refused("%s is not valid (%s); fix it before pushing" % (path, e)) from None
    return out


_URL = re.compile(r"github\.com(?::\d+)?[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", re.I)


def slug(url):
    """``owner/name`` of a GitHub URL, in lower case, or None."""
    m = _URL.search((url or "").strip())
    return ("%s/%s" % m.groups()).lower() if m else None


def _rule(name, rs):
    """(rule, is upstream) for repo ``name``, or (None, False)."""
    for r in rs:
        if name == r["upstream"]:
            return r, True
        if name in r["forks"]:
            return r, False
    return None, False


# --- the lookup --------------------------------------------------------------------

def _fetch(path):
    """GitHub's answer for ``path``: with ``gh`` when it is logged in, else without
    a login (the runner's other hosts have none; the repos are public)."""
    try:
        r = subprocess.run(["gh", "api", path], capture_output=True, text=True,
                           timeout=LOOKUP_S, stdin=subprocess.DEVNULL)
        if r.returncode == 0:
            return json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    import urllib.request
    req = urllib.request.Request("https://api.github.com/" + path, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "push-guard"})
    with urllib.request.urlopen(req, timeout=LOOKUP_S) as r:
        return json.loads(r.read())


def open_pulls(upstream, fork, branch):
    """The numbers of the open pull requests on ``upstream`` from ``fork``'s
    ``branch``. Raises Refused when GitHub cannot say."""
    from urllib.parse import quote
    path = "repos/%s/pulls?state=open&head=%s:%s" % (
        upstream, quote(fork.split("/")[0], safe=""), quote(branch, safe=""))
    try:
        got = _fetch(path)
        if not isinstance(got, list):
            raise ValueError("unexpected answer")
        return [p["number"] for p in got]
    except Exception as e:              # noqa: BLE001  no answer is a refusal
        raise Refused("cannot tell whether %s:%s has an open pull request on %s (%s)" % (
            fork, branch, upstream, e)) from None


# --- one push let through ----------------------------------------------------------

def _grant_path(what, h=None):
    from urllib.parse import quote
    return os.path.join(_home(h), "guard", quote(what, safe="") + ".json")


def allow(what, h=None):
    """Let one agent push of branch ``what`` (or one pull request action, ``pr:``)
    through, within the hour. Returns the file that says so."""
    import time
    p = _grant_path(what, h)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fp:
        json.dump({"what": what, "until": time.time() + GRANT_S}, fp)
    return p


def granted(what, h=None, use=False):
    import time
    p = _grant_path(what, h)
    try:
        with open(p) as fp:
            ok = json.load(fp)["until"] > time.time()
        if use or not ok:
            os.unlink(p)            # of two that race, only one unlinks it
        return ok
    except (OSError, ValueError, KeyError, TypeError):
        return False


# --- the checks --------------------------------------------------------------------

_HOW = " The owner can let one through from their own terminal: `wpk guard allow %s`."


def check_url(url, branches, h=None, use=False):
    """Raise Refused if a push of ``branches`` to ``url`` may not go. None among
    the branches stands for "which branch is not clear"."""
    name = slug(url)
    rule, up = _rule(name, rules(h))
    if rule is None:
        return
    if up:
        raise Refused("agents do not push to %s itself. Push to a branch of %s." % (
            name, " or ".join(rule["forks"])))
    for b in branches:
        if b is None:
            raise Refused("name the branch to push to %s (`git push origin <branch>`), so "
                          "it can be checked for an open pull request" % name)
        if granted(b, h, use):
            continue
        try:
            nums = open_pulls(rule["upstream"], name, b)
        except Refused as e:
            raise Refused("%s, so this is not pushed.%s" % (e, _HOW % shlex.quote(b))) from None
        if nums:
            raise Refused("%s:%s has an open pull request (%s#%s). A push there starts its CI "
                          "and notifies its reviewers, so agents do not.%s" % (
                              name, b, rule["upstream"], nums[0], _HOW % shlex.quote(b)))


def _git(folder, *args):
    r = subprocess.run(["git", "-C", folder] + list(args), capture_output=True, text=True,
                       stdin=subprocess.DEVNULL)
    return r.stdout.strip() if r.returncode == 0 else None


def push_urls(folder, remote):
    """The URLs ``git push <remote>`` goes to; a remote that is a URL is itself."""
    got = _git(folder, "remote", "get-url", "--push", "--all", remote)
    return got.splitlines() if got else [remote]


def check_push(folder, remote, branches, h=None, use=True):
    """``check_url`` for a push from ``folder``."""
    for u in push_urls(folder, remote):
        check_url(u, branches, h, use)


def check_pull(name, h=None, use=False):
    """Raise Refused if an agent may not open or change a pull request on
    ``owner/name``."""
    rule, up = _rule((name or "").lower(), rules(h))
    if up and not granted("pr:", h, use):
        raise Refused("agents do not open or change pull requests on %s: it starts CI and "
                      "notifies its reviewers.%s" % (rule["upstream"], _HOW % "--pr"))


def guarded(folder, h=None):
    """Whether a remote of ``folder`` is one of the repos."""
    rs = rules(h)
    if not rs or not folder:
        return False
    urls = _git(folder, "config", "--get-regexp", r"^remote\..*\.(push)?url$") or ""
    return any(_rule(slug(ln.split(None, 1)[-1]), rs)[0] for ln in urls.splitlines())


# --- a shell command ---------------------------------------------------------------

_START = (r"(?:^|[;&|(`\n{!]|\$\(|\b(?:then|do|else|if|while|until)\s)\s*"
          r"(?:(?:\w+=(?:'[^']*'|\"[^\"]*\"|[^\s'\"]*)|env(?:\s+-(?:u\s+\S+|\S+))*|command|exec|nohup|time|"
          r"timeout\s+(?:-\S+\s+)*\S+)\s+)*")
_REST = r"((?:\d?>&\d|&>|'[^']*'|\"(?:\\[\s\S]|[^\"\\])*\"|\\[\s\S]|[^;&|\n)`'\"\\])*)"
_CALL = re.compile(_START + r"(cd|(?:\S*/)?git|(?:\S*/)?gh|(?:\S*/)?wpk)(?=\s|$)" + _REST)
QUICK = re.compile(r"\bpush\b|\bgh\b|\bguard\b")
_GIT_ARG = ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env",
            "--exec-path")
_PUSH_ARG = ("-o", "--push-option", "--receive-pack", "--exec", "--repo")
_PR_OPS = ("create", "new", "reopen", "ready", "merge", "update-branch")
_API_PR = re.compile(r"repos/([^/\s]+/[^/\s?]+)/(pulls(?!/\d+/(?:comments|reviews|requested))"
                     r"|git/|merges|contents|branches|merge-upstream)", re.I)
_GQL = re.compile(r"createPullRequest\b|reopenPullRequest|markPullRequestReady|mergePullRequest|"
                  r"updatePullRequestBranch|PullRequestAutoMerge|enqueuePullRequest|"
                  r"updateRefs?\b|createCommitOnBranch|mergeBranch", re.I)


_HEREDOC = re.compile(r"^(.*)<<-?[ \t]*(?:'([\w.-]+)'|\"([\w.-]+)\"|\\([\w.-]+))(.*)\n"
                      r"(?:[\s\S]*?\n)??[ \t]*(?:\2|\3|\4)[ \t]*$", re.M)
_SHELL = re.compile(r"(?:^|[\s;&|(/])(?:ba|z|da|k)?sh(?=\s|$)")


def _heredocs(cmd):
    """``cmd`` without the text of its quoted heredocs (a file, a commit message),
    which the shell does not run; one a shell reads stays."""
    def cut(m):
        head = m.group(1) + m.group(5)
        return m.group(0) if _SHELL.search(head) or "ssh" in head else head
    return _HEREDOC.sub(cut, cmd)


def _words(text):
    """``text`` as the shell's words, redirections dropped; None if it will not parse."""
    try:
        ws = shlex.split(text, comments=True)
    except ValueError:
        return None
    out, skip = [], False
    for w in ws:
        if skip:
            skip = False
        elif re.match(r"^(?:\d|&)?>{1,2}(?:&\d)?$|^<$", w):
            skip = "&" not in w[1:]
        elif not re.match(r"^(?:\d|&)?>|^<", w):
            out.append(w)
    return out


def _path(base, arg):
    """``arg`` as a folder seen from ``base``, or None when it cannot be known."""
    p = os.path.expanduser(os.path.expandvars(arg))
    if "$" in p or "`" in p or "*" in p or base is None and not os.path.isabs(p):
        return None
    return os.path.join(base or "/", p)


def _named(cmd, rs):
    """Whether ``cmd`` spells out one of the repos."""
    names = [n for r in rs for n in [r["upstream"]] + r["forks"]]
    return any(re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(n), cmd, re.I) for n in names)


def _current(folder):
    """The branches a bare ``git push`` may write: the one checked out and the one
    it tracks."""
    b = _git(folder, "symbolic-ref", "-q", "--short", "HEAD")
    if not b:
        return [None]
    m = _git(folder, "config", "branch.%s.merge" % b) or ""
    return list(dict.fromkeys([b] + ([m[11:]] if m.startswith("refs/heads/") else [])))


def _refs(folder, specs):
    """The branches the refspecs write; None for one that cannot be told."""
    out = []
    for s in specs:
        dst = s.lstrip("+").rsplit(":", 1)[-1]
        if dst in ("HEAD", "@"):
            out += _current(folder)
        elif not dst or "*" in dst or "$" in dst or "`" in dst:
            out.append(None)
        elif dst.startswith("refs/tags/"):
            continue
        else:
            out.append(dst[11:] if dst.startswith("refs/heads/") else dst)
    return out


def _git_call(words, cwd, unclear, h):
    """Check one ``git`` command. Returns nothing; raises Refused."""
    i, bypass = 0, False
    while i < len(words) and words[i].startswith("-"):
        w = words[i]
        if w in _GIT_ARG and i + 1 < len(words):
            v = words[i + 1]
            if w == "-C":
                cwd = _path(cwd, v)
            elif w == "--git-dir":
                cwd = _path(cwd, v)
            bypass = bypass or (w in ("-c", "--config-env")
                                and v.lower().startswith("core.hookspath"))
            i += 1
        elif w.startswith("--git-dir="):
            cwd = _path(cwd, w.split("=", 1)[1])
        i += 1
    if words[i:i + 1] != ["push"]:
        return
    if cwd is None or not os.path.isdir(cwd):
        unclear("the folder it pushes from")
        return
    pos, every, remote, i = [], False, None, i + 1
    while i < len(words):
        w = words[i]
        if w == "--":
            pos += words[i + 1:]
            break
        if w in _PUSH_ARG:
            if w == "--repo" and i + 1 < len(words):
                remote = words[i + 1]
            i += 1
        elif w.startswith("--repo="):
            remote = w.split("=", 1)[1]
        elif w in ("--all", "--branches", "--mirror", "--prune"):
            every = True
        elif w == "--no-verify":
            bypass = True
        elif not w.startswith("-"):
            pos.append(w)
        i += 1
    if pos:
        remote, pos = pos[0], pos[1:]
    if remote and ("$" in remote or "`" in remote):
        unclear("the remote it pushes to")
        return
    if not remote:
        b = _git(cwd, "symbolic-ref", "-q", "--short", "HEAD") or ""
        remote = (_git(cwd, "config", "branch.%s.pushRemote" % b)
                  or _git(cwd, "config", "remote.pushDefault")
                  or _git(cwd, "config", "branch.%s.remote" % b) or "origin")
    urls = push_urls(cwd, remote)
    rs = rules(h)
    if not any(_rule(slug(u), rs)[0] for u in urls):
        return
    if bypass:
        raise Refused("a push here goes through its pre-push check; leave out --no-verify "
                      "and core.hooksPath")
    if every:
        names = [None]
    elif not pos:
        names = _current(cwd)
        if _git(cwd, "config", "--get-all", "remote.%s.push" % remote):
            names = [None]
    else:
        names = _refs(cwd, pos)
    for u in urls:
        check_url(u, names, h)


def _gh_call(words, cmd, cwd, h, use):
    """Check one ``gh`` command."""
    if not words:
        return
    if words[0] == "pr":
        op = next((w for i, w in enumerate(words) if i and not w.startswith("-")
                   and words[i - 1] not in ("-R", "--repo")), None)
        if op not in _PR_OPS:
            return
        repo = None
        for i, w in enumerate(words):
            if w in ("-R", "--repo") and i + 1 < len(words):
                repo = words[i + 1]
            elif w.startswith("--repo="):
                repo = w.split("=", 1)[1]
            elif w.startswith("-R") and len(w) > 2:
                repo = w[2:]
        if repo is None:                # a pull request's URL, GH_REPO, or this clone
            m = re.search(r"github\.com/([\w.-]+/[\w.-]+)/pull/|GH_REPO=['\"]?([\w./-]+)", cmd)
            repo = (m.group(1) or m.group(2)) if m else None
        if repo is not None:
            check_pull("/".join(repo.rstrip("/").split("/")[-2:]), h, use)
        elif guarded(cwd, h) or cwd is None and _named(cmd, rules(h)):
            for r in rules(h)[:1]:
                check_pull(r["upstream"], h, use)
    elif words[0] == "api":
        method, body = None, False
        for i, w in enumerate(words):
            if w in ("-X", "--method") and i + 1 < len(words):
                method = words[i + 1].upper()
            elif w.startswith("--method="):
                method = w.split("=", 1)[1].upper()
            elif w.startswith("-X") and len(w) > 2:
                method = w[2:].upper()
            body = body or w.startswith(("-f", "-F", "--field", "--raw-field", "--input"))
        if "graphql" in words[1:]:
            rs = rules(h)
            if _GQL.search(cmd) and rs and (guarded(cwd, h) or _named(cmd, rs)):
                check_pull(rs[0]["upstream"], h, use)
            return
        if (method or ("POST" if body else "GET")) == "GET":
            return
        for w in words[1:]:
            m = _API_PR.search(w)
            if not m:
                continue
            rule, up = _rule(m.group(1).lower(), rules(h))
            if rule is None:
                continue
            if up and m.group(2).lower().startswith("pulls"):
                check_pull(m.group(1), h, use)
            elif not m.group(2).lower().startswith("pulls"):
                raise Refused("change branches of %s with `git push`, not the API, so they "
                              "can be checked" % m.group(1))


def command(cmd, cwd, h=None, use=False):
    """Raise Refused if shell command ``cmd``, run in ``cwd``, does what an agent
    may not. It reads the usual ways to write a push; aliases and scripts are the
    pre-push hook's."""
    if not isinstance(cmd, str) or not QUICK.search(cmd):
        return
    cmd = _heredocs(cmd).replace("\\\n", "")        # a line that goes on
    rs = rules(h)
    here = cwd or os.getcwd()

    def unclear(what):
        if guarded(here, h) or _named(cmd, rs):
            raise Refused("cannot tell %s; run the push by itself with plain names" % what)
    if not rs:
        return
    at = here
    for m in _CALL.finditer(cmd):
        prog, words = os.path.basename(m.group(1)), _words(m.group(2))
        if words is None:
            if re.search(r"\bpush\b|\bpr\b|\bapi\b", m.group(2)):
                unclear("what this command does")
            continue
        if prog == "cd":
            at = _path(at, words[0] if words else "~")
        elif prog == "git":
            _git_call(words, at, unclear, h)
        elif prog == "gh":
            _gh_call(words, cmd, at, h, use)
        elif words[:2] == ["guard", "allow"]:
            raise Refused("only the owner allows a guarded push, from their own terminal")


# --- the hooks ---------------------------------------------------------------------

def hook(event, h=None):
    """A PreToolUse event's refusal, or None. Any error in a command that spells out
    a push or a pull request in one of the repos is a refusal; elsewhere it passes."""
    if not isinstance(event, dict):
        return None
    inp = event.get("tool_input")
    cmd = inp.get("command") if isinstance(inp, dict) else None
    if not isinstance(cmd, str) or not QUICK.search(cmd):
        return None
    cwd = event.get("cwd") if isinstance(event.get("cwd"), str) else None
    try:
        command(cmd, cwd, h, use=True)
    except Refused as e:
        return "wpk: %s" % e
    except Exception as e:              # noqa: BLE001
        try:
            near = guarded(cwd or os.getcwd(), h) or _named(cmd, rules(h))
        except Exception:               # noqa: BLE001
            near = True
        if near:
            return "wpk: the push guard failed (%s: %s), so this is refused" % (
                type(e).__name__, e)
    return None


def pre_push(url, lines, h=None):
    """Git's pre-push hook: ``lines`` are ``<ref> <id> <remote ref> <id>``."""
    names = []
    for ln in lines:
        p = ln.split()
        if len(p) == 4 and p[2].startswith("refs/heads/"):
            names.append(p[2][11:])
    check_url(url, names, h, use=True)


# --- setting it up -----------------------------------------------------------------

GIT_HOOKS = ("applypatch-msg", "pre-applypatch", "post-applypatch", "pre-commit",
             "pre-merge-commit", "prepare-commit-msg", "commit-msg", "post-commit",
             "pre-rebase", "post-checkout", "post-merge", "pre-push", "post-rewrite",
             "pre-auto-gc")

_HOOK = """#!/bin/sh
# wpk's push guard (docs/sub-packets.md section 5); `wpk guard remove` takes it out.
# Runs the clone's own hook of this name, after the check for pre-push.
name=$(basename "$0")
own="$(git rev-parse --git-common-dir)/hooks/$name"
if [ "$name" = pre-push ]; then
    refs=$(cat)
    if [ -n "%(env)s" ]; then
        printf '%%s\\n' "$refs" | %(cmd)s pre-push "$@" || exit 1
    fi
    [ -x "$own" ] || exit 0
    printf '%%s\\n' "$refs" | "$own" "$@"
    exit
fi
[ -x "$own" ] || exit 0
exec "$own" "$@"
"""


def _dir():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "wpk", "guard")


def _cmd():
    return " ".join(shlex.quote(a) for a in (sys.executable, os.path.abspath(__file__)))


def _keys(rs):
    """The git config conditions that hold in a clone of one of the repos."""
    names = [n for r in rs for n in [r["upstream"]] + r["forks"]]
    return ["includeIf.hasconfig:remote.*.url:%s%s%s.path" % (pre, n, suf)
            for n in names for pre in ("**/", "*:") for suf in ("", ".git")]


def _settings():
    d = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    return os.path.join(d, "settings.json")


def _ours(group):
    return any(re.search(r"guard\.py'? hook$", str(k.get("command", "")))
               for k in group.get("hooks") or () if isinstance(k, dict))


def _claude(on):
    """Put the Bash hook in (or take it out of) your Claude Code settings; the rest
    of the file is kept."""
    p = _settings()
    try:
        with open(p) as fp:
            d = json.load(fp)
    except FileNotFoundError:
        d = {}
    hooks = d.setdefault("hooks", {})
    pre = [g for g in hooks.get("PreToolUse") or [] if not _ours(g)]
    if on:
        pre.append({"matcher": "Bash", "hooks": [
            {"type": "command", "command": _cmd() + " hook", "timeout": 60}]})
    hooks["PreToolUse"] = pre
    if not pre:
        del hooks["PreToolUse"]
    if not hooks:
        del d["hooks"]
    from work_packet import fsutil
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fsutil.atomic_write(os.path.realpath(p), json.dumps(d, indent=2) + "\n")


def _global(*args):
    return subprocess.run(["git", "config", "--global"] + list(args), capture_output=True,
                          text=True)


def _included(inc):
    """The conditions in your git config that include ``inc``."""
    r = _global("--null", "--get-regexp", r"^includeif\..*\.path$")
    got = [x.split("\n", 1) for x in r.stdout.split("\0") if "\n" in x]
    return [k for k, v in got if v == inc]


def remove():
    inc = os.path.join(_dir(), "gitconfig")
    for k in _included(inc):
        _global("--unset-all", k, "^%s$" % re.escape(inc))
        _global("--remove-section", k[:-len(".path")])
    _claude(False)


def install(h=None):
    """Set up the git and Claude Code hooks on this host, for the repos in
    ``guard.toml``. Returns the git conditions written."""
    rs = rules(h)
    if not rs:
        raise Refused("no repos in %s" % os.path.join(_home(h), FILE))
    d = _dir()
    hd = os.path.join(d, "hooks")
    os.makedirs(hd, exist_ok=True)
    text = _HOOK % {"env": "".join("$" + k for k in AGENT_ENV), "cmd": _cmd()}
    for n in GIT_HOOKS:
        p = os.path.join(hd, n)
        with open(p + ".new", "w") as fp:
            fp.write(text)
        os.chmod(p + ".new", 0o755)
        os.replace(p + ".new", p)
    inc = os.path.join(d, "gitconfig")
    with open(inc, "w") as fp:
        fp.write("[core]\n\thooksPath = %s\n" % hd)
    remove()
    keys = _keys(rs)
    for k in keys:
        r = _global(k, inc)
        if r.returncode:
            raise Refused("git config: %s" % r.stderr.strip())
    _claude(True)
    return keys


def status(h=None):
    """``{repos, git, claude}``: what is guarded, and which hooks are in on this host."""
    rs = rules(h)
    have = {k.lower() for k in _included(os.path.join(_dir(), "gitconfig"))}
    try:
        with open(_settings()) as fp:
            pre = (json.load(fp).get("hooks") or {}).get("PreToolUse") or []
    except (OSError, ValueError):
        pre = []
    return {"repos": rs, "git": bool(rs) and have >= {k.lower() for k in _keys(rs)},
            "claude": any(_ours(g) for g in pre)}


def clean_path():
    """For a hook run by path: the package folder it puts on ``sys.path`` would hide
    the stdlib's ``sched``; its parent finds ``work_packet``."""
    here = os.path.dirname(os.path.abspath(__file__))
    if sys.path and os.path.abspath(sys.path[0]) == here:
        sys.path[0] = os.path.dirname(here)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["hook"]:
        try:
            event = json.load(sys.stdin)
        except Exception:               # noqa: BLE001
            return 0
        why = hook(event)
        if why:
            sys.stderr.write(why + "\n")
        return 2 if why else 0
    if argv[:1] == ["pre-push"] and len(argv) == 3:
        try:
            pre_push(argv[2], sys.stdin.read().splitlines())
        except Refused as e:
            sys.stderr.write("wpk: %s\n" % e)
            return 1
        return 0
    sys.stderr.write("usage: guard.py hook | pre-push <remote> <url>\n")
    return 1


if __name__ == "__main__":
    clean_path()
    sys.exit(main())
