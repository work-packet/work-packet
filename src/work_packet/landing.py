"""Landing: the work of a sub-packet reaches the branch it is for (docs/sub-packets.md §9).

A packet that sent work out by a request manages it to the end: the sub commits on its
own branch and stops; the packet that asked checks the work, merges it, pushes it, and
closes the sub (``review:`` in its memento, ``upward.py``). The owner says yes once, to a
question with ``lands: [{repo, into}]``, usually the one that sends the request.

``unlanded`` is what keeps a parent from closing work that is on no branch anyone uses.
"""

import os
import re
import subprocess

from . import journal

FETCH_S = 60


def key(url):
    """What two spellings of one repo (ssh, https, a path) have in common: its last two parts."""
    parts = [p for p in re.split(r"[/:]", str(url or "").strip().rstrip("/")) if p]
    if parts:
        parts[-1] = re.sub(r"\.git$", "", parts[-1])
    return "/".join(parts[-2:]).lower()


def answers(records):
    """``{repo key: {"repo", "into", "yes"}}``: what the owner said about landing. A later
    answer about the same repo takes the place of an earlier one."""
    from . import questions
    out = {}
    for r in records:
        if r.get("type") != "handoff":
            continue
        got = r.get("answers") or {}
        for q in r.get("questions") or ():
            if q.get("id") in got:
                for x in q.get("lands") or ():
                    out[key(x["repo"])] = dict(x, yes=questions.is_yes(got[q["id"]]))
    return out


def of(pkt):
    return answers(journal.read(pkt.journal_path).records)


def _git(repo, *args, timeout=30):
    try:
        p = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True,
                           timeout=timeout, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return p.returncode, (p.stdout if p.returncode == 0 else p.stderr).strip()


def _clones(sub):
    work = os.path.join(sub.path, "work")
    if not os.path.isdir(work):
        return []
    return [os.path.join(work, n) for n in sorted(os.listdir(work))
            if os.path.exists(os.path.join(work, n, ".git"))]


def _default(repo):
    code, ref = _git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    return ref.split("/", 1)[1] if code == 0 and "/" in ref else "main"


def unlanded(pkt, sub):
    """Why ``pkt`` may not accept the work of ``sub`` yet, or None: commits that are not on
    the branch the owner agreed to, or that the owner was never asked about. A repo whose
    landing the owner refused, and one without a remote, have nowhere to go."""
    said = of(pkt)
    for repo in _clones(sub):
        code, url = _git(repo, "remote", "get-url", "origin")
        if code:
            continue
        x = said.get(key(url))
        if x and not x["yes"]:
            continue
        name, into = os.path.basename(repo), x["into"] if x else _default(repo)
        code, err = _git(repo, "fetch", "--quiet", "origin", into, timeout=FETCH_S)
        if code:
            return "cannot tell whether %s is on %s: %s" % (name, into, err[-200:])
        if _git(repo, "merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD")[0] == 0:
            continue
        code, left = _git(repo, "cherry", "FETCH_HEAD", "HEAD")
        if code == 0 and not any(ln.startswith("+") for ln in left.splitlines()):
            continue                    # rebased or picked: the same changes are there
        head = _git(repo, "rev-parse", "--short", "HEAD")[1]
        if x:
            return "%s %s is not on origin/%s yet: merge it from %s and push" % (
                name, head, into, repo)
        return "%s %s is not on origin/%s, and the owner has not said it may go there: ask, " \
            "with `lands: [{repo: %s, into: %s}]`" % (name, head, into, url, into)
    return None


def section(pkt):
    """For the prompt: where the owner lets this packet land work."""
    xs = [x for x in of(pkt).values() if x["yes"]]
    if not xs:
        return ""
    return "The owner said yes to landing checked work, by you, without asking again: %s. A plain " \
        "push only, never a force-push; if the merge has conflicts you can't settle by the " \
        "checks, ask.\n" % "; ".join("%s into %s" % (x["repo"], x["into"]) for x in xs)
