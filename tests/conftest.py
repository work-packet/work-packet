"""Shared fixtures. ``make_project`` builds a project the way the executor will."""

import os
import tempfile
import threading
import uuid

import pytest
import tomli_w

from work_packet import frontmatter, journal
from work_packet.packet import Packet, new_status

# Never the host's ~/.wpk, not even between tests: a thread a test left running
# may call registry.home() after the test's own WPK_HOME is undone, and the
# first use of ~/.wpk renames the host's ~/.work-packet (docs/wpk-rename-plan.md).
SESSION_HOME = os.environ["WPK_HOME"] = os.path.join(
    tempfile.mkdtemp(prefix="wpk-test-home-"), ".wpk")

NOW = "2026-10-21T18:00:00Z"
ROOT = "3f0c9a2e-6d1b-4c61-9a57-0d5e7f1b2c3d"
NS_WPK = uuid.UUID("6f0c3e1a-8b7d-5c2e-9f4a-1d3b5e7a9c0b")
MODEL = "claude-haiku-4-5-20251001"


@pytest.fixture(autouse=True)
def _own_home(monkeypatch, tmp_path_factory):
    """A test no fixture gave a home gets an empty one of its own, not the
    session's (and never the host's ~/.wpk)."""
    if os.environ.get("WPK_HOME") == SESSION_HOME:
        monkeypatch.setenv("WPK_HOME", os.path.join(str(tmp_path_factory.mktemp("u")), ".wpk"))


@pytest.fixture(autouse=True)
def _no_site_config(monkeypatch):
    """No test reads the host's /etc/wpk/config.toml, or puts its databases in
    the host's ``$WPK_STATE_DIR``."""
    monkeypatch.setenv("WPK_SITE_CONFIG", "")
    monkeypatch.delenv("WPK_STATE_DIR", raising=False)
    from work_packet import guard           # the suite may run in an agent's session
    for k in guard.AGENT_ENV + ("WPK_WPID",):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture(autouse=True)
def _no_user_skills(monkeypatch, tmp_path_factory):
    """Opening an editor installs /wpk-checkpoint (skills.py): never in the host's
    ~/.claude or ~/.codex."""
    d = str(tmp_path_factory.mktemp("skills"))     # an env var: subprocesses get it too
    monkeypatch.setenv("WPK_SKILLS_DIRS", os.pathsep.join([os.path.join(d, "claude"),
                                                           os.path.join(d, "codex")]))


@pytest.fixture(autouse=True)
def _no_installed_templates(monkeypatch):
    """Task templates that packages installed in this environment provide
    (``work_packet.templates``) are not offered: tests see only the templates
    they write. A test that installs fake entry points replaces this."""
    import importlib.metadata
    from work_packet import plugins
    real = importlib.metadata.entry_points

    def eps(group=None, **kw):
        if group == "work_packet.templates":
            return []
        return real(**kw) if group is None else real(group=group, **kw)
    monkeypatch.setattr(importlib.metadata, "entry_points", eps)
    plugins._cache.pop("work_packet.templates", None)
    yield
    plugins._cache.pop("work_packet.templates", None)


@pytest.fixture(autouse=True)
def _no_host_transcripts(monkeypatch):
    """The token ledger's collector never reads the host's ~/.claude and ~/.codex
    transcripts or its live processes."""
    monkeypatch.setenv("WPK_LEDGER_CLAUDE_DIR", "")
    monkeypatch.setenv("WPK_LEDGER_CODEX_DIR", "")
    monkeypatch.setenv("WPK_LEDGER_PROC", "")


@pytest.fixture(autouse=True)
def _no_brief_model(monkeypatch):
    """No test asks a model for the focus brief: the model "fails" and the scored
    brief stands, unless a test passes its own ``ask``."""
    from work_packet import briefagent
    monkeypatch.setattr(briefagent, "ask", lambda prompt, **kw: ("", 0.0))


@pytest.fixture(autouse=True)
def _clone_with_git(monkeypatch):
    """New packets clone with git unless a test asks for ivpm: the host's ivpm
    (or none) must not decide what a test does."""
    from work_packet import schema
    monkeypatch.setitem(schema.CONFIG_DEFAULTS, "clone_tool", "git")


@pytest.fixture(autouse=True)
def _finish_livecard_flush():
    """The board updates cards in a thread after each request (dash/app.py); one
    still running would read the next test's state (it loads plugins, say)."""
    yield
    for t in threading.enumerate():
        if t.name.endswith("(flush)"):
            t.join(30)


@pytest.fixture(autouse=True)
def _fresh_step_cache():
    """Finished steps are kept by folder (stepcache.py); no test sees another's."""
    yield
    from work_packet import stepcache
    from work_packet.dash import data
    stepcache.clear()
    data.forget_cards()


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch):
    """Commits work on a host with no git identity (CI runners)."""
    for k, v in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                 ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(k, v)


def child_wpid(parent, step, index):
    return str(uuid.uuid5(NS_WPK, "%s:%d:%d" % (parent, step, index)))


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fp:
        fp.write(text)


def _new_packet(pdir, wpid, project, instruction, parent=None, spawn_key=None):
    path = os.path.join(pdir, wpid)
    os.makedirs(os.path.join(path, "state"))
    pkt = Packet(path)
    pkt.save_status(new_status(wpid, project, MODEL, NOW, parent, spawn_key))
    _write(pkt.memento_path, instruction)
    _write(pkt.journal_path, "")
    return pkt


def _commit(pkt, n, spawn=(), resume="now"):
    """Record step ``n`` of ``pkt`` as committed, spawning ``spawn`` (names)."""
    meta, _ = pkt.load_status()
    kids = []
    for i, name in enumerate(spawn):
        w = child_wpid(pkt.wpid, n, i)
        kids.append({"name": name, "wpid": w, "spawn_key": "%s:%d:%d" % (pkt.wpid, n, i),
                     "instruction": "Write Hello World to state/p.md, then finish.\n",
                     "copy": [], "model": None})
    summary = "Did step %d.\n" % n
    journal.append(pkt.journal_path, {"type": "step-start", "t": NOW, "step": n,
                                      "attempt": 1, "model": MODEL,
                                      "session_id": str(uuid.uuid4())})
    journal.append(pkt.journal_path, {"type": "commit-begin", "t": NOW, "step": n,
                                      "decision": {"state": "RUNNABLE", "resume_expr": resume,
                                                   "wake_at": None, "reason": None,
                                                   "model": MODEL, "summary": summary,
                                                   "spawn": kids}})
    pdir = os.path.dirname(pkt.path)
    for k in kids:
        _new_packet(pdir, k["wpid"], meta["project"], k["instruction"],
                    parent=pkt.wpid, spawn_key=k["spawn_key"])
        os.makedirs(pkt.children_dir, exist_ok=True)
        os.symlink(os.path.join("..", "..", k["wpid"]),
                   os.path.join(pkt.children_dir, k["wpid"]))
        meta["children"].append(k["wpid"])
    sd = pkt.step_dir(n)
    os.makedirs(sd)
    for f in ("prompt.md", "result.md", "summary.md", "state.diff"):
        _write(os.path.join(sd, f), "")
    fm = {"resume": resume}
    if spawn:
        fm["spawn"] = [{"name": k["name"], "instruction": k["instruction"]} for k in kids]
    _write(pkt.memento_path, frontmatter.dump(fm, "Read state/count.md and add one.\n"))
    meta.update(step=n, resume_expr=resume, updated=NOW)
    pkt.save_status(meta, summary)
    journal.append(pkt.journal_path, {"type": "commit-end", "t": NOW, "step": n})


def make_project(base, name="demo", steps=0, spawn_at=None):
    """A valid project at ``base/name`` with a root that has committed ``steps`` steps.

    ``spawn_at=k`` makes step k spawn one child named ``hello``.
    Returns (project dir, root Packet).
    """
    proj = os.path.join(str(base), name)
    os.makedirs(os.path.join(proj, "packets"))
    with open(os.path.join(proj, "project.toml"), "wb") as fp:
        tomli_w.dump({"name": name, "root": ROOT, "created": NOW, "template": "blank@1",
                      "tz": "UTC", "permissions": {"allowed_tools": ["Read", "Write"]}}, fp)
    _write(os.path.join(proj, "prompt.md"), "Count to 8.\n")
    root = _new_packet(os.path.join(proj, "packets"), ROOT, name,
                       "Read state/count.md and add one.\n")
    _write(os.path.join(root.state_dir, "count.md"), "0\n")
    for n in range(1, steps + 1):
        _commit(root, n, spawn=["hello"] if n == spawn_at else ())
    return proj, root


@pytest.fixture
def project(tmp_path):
    """A project whose root has run 3 steps and spawned one child at step 2."""
    return make_project(tmp_path, steps=3, spawn_at=2)


FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fakemodel", "fake_claude.py")


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """The fake model and an empty runner home. Returns a setter for behaviour and fault."""
    import shlex
    import sys
    monkeypatch.setenv("WPK_CLAUDE", "%s %s" % (shlex.quote(sys.executable), shlex.quote(FAKE)))
    monkeypatch.setenv("WPK_HOME", str(tmp_path / "wpk-home"))
    monkeypatch.setenv("WPK_NOW", NOW)
    monkeypatch.delenv("WPK_FAULT_AT", raising=False)
    monkeypatch.setenv("WPK_FAKE_BEHAVIOR", "add_one")
    monkeypatch.delenv("WPK_FAKE_FAULT", raising=False)

    def use(behavior=None, fault=None):
        if behavior is not None:
            monkeypatch.setenv("WPK_FAKE_BEHAVIOR", behavior)
        if fault:
            monkeypatch.setenv("WPK_FAKE_FAULT", fault)
        else:
            monkeypatch.delenv("WPK_FAKE_FAULT", raising=False)
    return use


# --- the scheduler (docs/scheduler-plan.md T-b) ------------------------------------

class FakeLocal:
    """A backend that starts nothing until the test says so: ``start(ref)``,
    ``finish(ref, code)``, ``lose(ref, why)``. Jobs pend until started."""
    name = "local"
    poll_s = 0.05
    holds_room_while_pending = True

    def __init__(self):
        self.jobs = {}                 # ref -> {"task", "state", "code", "why"}
        self.cancelled = []
        self.n = 0

    def submit(self, task):
        self.n += 1
        ref = "f%d" % self.n
        self.jobs[ref] = {"task": task, "state": "PENDING", "code": None, "why": None}
        return ref

    def poll(self, refs):
        from work_packet.sched.backends import JobState
        out = {}
        for r in refs:
            j = self.jobs.get(r)
            if j is None:
                out[r] = JobState("DONE")
            elif j["state"] == "LOST":
                out[r] = JobState("LOST", reason=j["why"], counted=False)
            else:
                out[r] = JobState(j["state"], code=j["code"])
        return out

    def cancel(self, ref, hard=False):
        self.cancelled.append((ref, hard))
        j = self.jobs.get(ref)
        if j is not None and j["state"] in ("PENDING", "RUNNING"):
            j.update(state="DONE", code=None if j["state"] == "PENDING" else -15)

    def list_ours(self):
        return {}

    def running(self):
        return [r for r, j in self.jobs.items() if j["state"] == "RUNNING"]

    def close(self):
        pass

    def start(self, ref):
        self.jobs[ref]["state"] = "RUNNING"

    def finish(self, ref, code=0):
        self.jobs[ref].update(state="DONE", code=code)

    def lose(self, ref, why="preempted"):
        self.jobs[ref].update(state="LOST", why=why)

    def tasks(self):
        return [j["task"] for j in self.jobs.values()]


@pytest.fixture
def fakelocal():
    return FakeLocal()
