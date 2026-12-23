"""A packet manages the work it sent out until it has landed (docs/sub-packets.md §9)."""

import os
import subprocess

import pytest

from test_checkin import _root, _set, _stop, fam     # noqa: F401 - a fixture
from work_packet import (checkin, clock, executor, journal, landing, questions, registry, requests,
                         schema, upward, views)

OK = [{"packet": "a", "verdict": "accept", "checked": "ran the bench: 72 same"}]
BACK = [{"packet": "a", "verdict": "return", "checked": "it hangs", "todo": "fix the hang"}]


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@x"]
                          + list(args), check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo, name):
    (repo / name).write_text(name)
    git(repo, "add", name)
    git(repo, "commit", "-qm", name)


@pytest.fixture
def out(fam, tmp_path):                                             # noqa: F811
    """``boss`` asked ``a`` for work; ``a`` finished it, on a branch, not pushed."""
    boss, a = _root("boss"), _root("a")
    requests._save({"id": "r", "title": "Fix it", "state": "open", "managed": True,
                    "sent": "2026-01-01T00:00:00Z",
                    "from": {"project": "boss", "wpid": boss.wpid, "path": boss.path},
                    "to": {"project": "a", "wpid": a.wpid, "path": a.path, "batch": 1}})
    origin = tmp_path / "zuspec" / "tool.git"
    origin.mkdir(parents=True)
    git(origin, "init", "-q", "--bare", "-b", "main")
    seed = tmp_path / "seed"
    git(tmp_path, "clone", "-q", str(origin), str(seed))
    git(seed, "checkout", "-q", "-B", "main")
    _commit(seed, "one")
    git(seed, "push", "-q", "origin", "main")
    work = os.path.join(a.path, "work", "tool")
    git(tmp_path, "clone", "-q", str(origin), work)
    git(work, "switch", "-qc", "wpk/a")
    _commit(type(tmp_path)(work), "fix")
    _stop("a", stopped=schema.format_timestamp(clock.now()), lifecycle="open")
    return seed, work, str(origin)


def _answer(repo, a="yes", into="main"):
    journal.append(_root("boss").journal_path, {
        "type": "handoff", "t": "2026-01-01T00:00:00Z", "by": "me@x", "answers": {"s": a},
        "questions": questions.normalise([{"id": "s", "q": "Send it?", "request": "r",
                                           "lands": [{"repo": repo, "into": into}]}])})


def test_two_spellings_of_a_repo():
    k = "zuspec/zuspec-synth"
    for u in ("ssh://git@host:222/zuspec/zuspec-synth.git", "git@github.com:zuspec/zuspec-synth",
              "https://github.com/Zuspec/zuspec-synth.git/"):
        assert landing.key(u) == k


def test_accept_waits_until_the_work_has_landed(out):
    seed, work, origin = out
    boss = _root("boss")
    say = lambda: upward.of_step(boss, {"review": OK})              # noqa: E731
    assert "the owner has not said it may go there" in say() and "lands:" in say()
    _answer(origin)
    assert "not on origin/main yet: merge it from %s" % work in say()
    git(seed, "pull", "-q", "--no-rebase", "--no-edit", work, "wpk/a")
    git(seed, "push", "-q", "origin", "main")
    assert say() is None


def test_a_rebased_landing_counts(out):
    seed, work, origin = out
    _answer(origin)
    _commit(seed, "other")
    git(seed, "fetch", "-q", work, "wpk/a")
    git(seed, "cherry-pick", "FETCH_HEAD")
    git(seed, "push", "-q", "origin", "main")
    assert upward.of_step(_root("boss"), {"review": OK}) is None


def test_the_owner_may_keep_it_off_the_branch(out):
    _answer(out[2])
    _answer(out[2], "no")
    assert upward.of_step(_root("boss"), {"review": OK}) is None
    assert landing.section(_root("boss")) == ""


def test_the_parent_closes_it_without_a_managed_project(out):
    boss, a = _root("boss"), _root("a")
    assert upward.until(a, "COMPLETED") and upward.until(a, "FAILED") is None
    assert upward.until(_root("b"), "COMPLETED") is None            # nobody asked it for this
    assert upward.to_close(boss) == ["a"]
    assert "Yours to close:** `a`" in requests.section(boss.wpid)
    upward.queue(boss, 1, {"review": OK, "decided_at": upward.seen_at(boss, OK)}, "9999")
    assert upward.run() == [("a", "accept: boss")]
    assert a.load_status()[0]["lifecycle"] == "done"
    assert upward.to_close(boss) == [] and "Yours to close" not in requests.section(boss.wpid)


def test_only_work_it_asked_for(out):
    e = registry.get("boss")
    _stop("b", lifecycle="open")
    assert "did not ask for this work" in upward.refusal(e, [dict(OK[0], packet="b")])
    assert upward.refusal(e, OK) is None
    assert upward.refusal(e, answer=[{"packet": "a", "id": "q", "answer": "x", "because": "y"}])


def test_done_waits_for_what_is_out(out):
    boss = _root("boss")
    assert "the work of a is not closed" in upward.unfinished(boss, {})
    assert upward.unfinished(boss, {"review": OK}) is None
    assert "has not finished" in upward.unfinished(boss, {"review": BACK})
    _set("a", state="NEEDS_INPUT")
    assert "has not finished" in upward.unfinished(boss, {})
    _set("a", state="COMPLETED", lifecycle="done")                  # you closed it
    assert upward.unfinished(boss, {}) is None


def test_a_request_from_before_does_not_hold_its_packet(out):
    e = requests.get(_root("boss").wpid, "r")
    del e["managed"]
    requests._save(e)
    assert upward.unfinished(_root("boss"), {}) is None and upward.to_close(_root("boss")) == []
    assert upward.refusal(registry.get("boss"), OK) is None         # but it may close it


def test_the_delegate_is_told_not_to_push():
    t = requests.instruction({"title": "T", "to": "a"}, "Do it.", "boss", "12345678-x")
    assert "Do not push or merge, and do not ask the owner to" in t


def test_the_question(out):
    q = {"id": "s", "q": "Send it?", "lands": [{"repo": "u", "into": "main"}]}
    assert questions.validate([q]) == []
    assert "without asking again: u into main" in "\n".join(
        questions.as_text(questions.normalise([q])[0]))
    for bad in ({"lands": []}, {"lands": [{"repo": "u"}]}, {"choices": ["a", "b"]},
                {"weight": "confirm"}):
        assert questions.validate([dict(q, **bad)])
    assert upward.owners(q) == "it allows a push"
