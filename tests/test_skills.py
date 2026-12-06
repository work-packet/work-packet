"""The /wpk-checkpoint skill (docs/session-checkpoint.md §4.1)."""

import os

from work_packet import frontmatter, skills


def test_dirs_follow_the_harness_homes(tmp_path):
    import importlib
    real = importlib.reload(skills)         # the real dirs(), not conftest's
    try:
        assert real.dirs({"WPK_SKILLS_DIRS": "/a" + os.pathsep + "/b"}) == ["/a", "/b"]
        got = real.dirs({"CLAUDE_CONFIG_DIR": "/c", "CODEX_HOME": "/x"})
        assert got == ["/c/skills", "/x/skills"]
        home = os.path.expanduser("~")
        assert real.dirs({}) == [os.path.join(home, ".claude", "skills"),
                                 os.path.join(home, ".codex", "skills")]
    finally:
        importlib.reload(skills)


def test_install(tmp_path, monkeypatch):
    d = [str(tmp_path / "claude"), str(tmp_path / "codex")]
    monkeypatch.setattr(skills, "dirs", lambda environ=None: d)
    names = ["wpk-checkpoint", "wpk-handoff", "wpk-note", "wpk-todo", "wpk-done",
             "wpk-dispatch"]
    assert sorted(skills.install()) == sorted(os.path.join(x, n, "SKILL.md")
                                              for x in d for n in names)
    got = [os.path.join(x, "wpk-checkpoint", "SKILL.md") for x in d]
    meta, body = frontmatter.load(got[0])
    assert meta["name"] == "wpk-checkpoint" and "packet's folder" in body
    assert "checkpoint -m" in body and skills.MARK in body
    meta, body = frontmatter.load(os.path.join(d[0], "wpk-handoff", "SKILL.md"))
    assert meta["name"] == "wpk-handoff" and "handoff . --note-file -" in body and "--after-me" in body
    assert skills.install() == []                       # already current
    with open(got[1], "w") as fp:                       # someone made it their own
        fp.write("mine\n")
    with open(got[0], "a") as fp:                       # ours, but changed
        fp.write("old\n")
    assert skills.install() == [got[0]]
    assert open(got[1]).read() == "mine\n"


def test_opening_an_editor_installs_it(tmp_path, fake, monkeypatch):
    from test_dash_tasks import _new
    from work_packet import ide
    monkeypatch.chdir(tmp_path)
    _new("a")
    ide.resolve("a")
    assert all(os.path.isfile(os.path.join(x, "wpk-checkpoint", "SKILL.md"))
               for x in skills.dirs())


def test_command_is_an_absolute_path(tmp_path, monkeypatch):
    """A session's PATH may not have wpk (direnv unloads it outside its repo), so
    the skills name it by path, as the hooks do: the script beside this Python,
    else this Python's -m work_packet."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    py = bindir / "python"
    monkeypatch.setattr(skills.sys, "executable", str(py))
    assert skills.command() == "%s -m work_packet checkpoint" % py
    wpk = bindir / "wpk"
    wpk.write_text("#!/bin/sh\n")
    wpk.chmod(0o755)
    assert skills.command() == "%s checkpoint" % wpk
    assert "`%s show .`" % wpk in skills.texts()["wpk-handoff"]
