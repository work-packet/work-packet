"""``.work-packet`` becomes ``.wpk`` (docs/wpk-rename-plan.md)."""

import json
import os
import socket
import subprocess
import uuid

import pytest

from work_packet import check, layout, registry, rename


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(registry, "_homes", {})
    monkeypatch.setenv("HOME", str(tmp_path / "u"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    (tmp_path / "u").mkdir()


def test_the_home_is_renamed_on_first_use(tmp_path, monkeypatch):
    monkeypatch.delenv("WPK_HOME", raising=False)
    real = tmp_path / "shared-home"
    real.mkdir()
    os.symlink(str(real), str(tmp_path / "u" / ".work-packet"))
    h = registry.home()
    assert h == str(tmp_path / "u" / ".wpk")
    assert os.readlink(h) == str(real)
    assert not os.path.lexists(tmp_path / "u" / ".work-packet")
    assert registry.home() == h


def test_a_new_home_is_wpk(tmp_path, monkeypatch):
    monkeypatch.delenv("WPK_HOME", raising=False)
    assert registry.home() == str(tmp_path / "u" / ".wpk")
    assert not os.path.lexists(registry.home())           # nothing is made by looking


def test_an_old_wpk_home_setting_finds_the_moved_home(tmp_path, monkeypatch):
    (tmp_path / "u" / ".wpk").mkdir()
    monkeypatch.setenv("WPK_HOME", str(tmp_path / "u" / ".work-packet"))
    assert registry.home() == str(tmp_path / "u" / ".wpk")


def test_a_new_wpk_home_setting_moves_a_host_not_yet_moved(tmp_path, monkeypatch):
    (tmp_path / "u" / ".work-packet").mkdir()
    monkeypatch.setenv("WPK_HOME", str(tmp_path / "u" / ".wpk"))
    assert registry.home() == str(tmp_path / "u" / ".wpk")
    assert os.path.isdir(tmp_path / "u" / ".wpk")


def test_an_explicit_home_of_another_name_is_left_alone(tmp_path, monkeypatch):
    (tmp_path / "u" / ".work-packet").mkdir()
    monkeypatch.setenv("WPK_HOME", str(tmp_path / "elsewhere"))
    assert registry.home() == str(tmp_path / "elsewhere")
    assert os.path.isdir(tmp_path / "u" / ".work-packet")


# --- projects -----------------------------------------------------------------

def _project(tmp_path, name="p"):
    """A packet-layout project still at .work-packet, in a git clone, with one
    run, a home link to it and a Claude Code session folder for it."""
    h = tmp_path / "home"
    (h / "runs").mkdir(parents=True, exist_ok=True)
    folder = tmp_path / name
    folder.mkdir()
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    with open(folder / ".git" / "info" / "exclude", "a") as fp:
        fp.write("/.work-packet\n/%s.wp.md\n" % name)
    old = folder / ".work-packet"
    wpid = str(uuid.uuid4())
    run = old / "runs" / wpid
    (run / "work").mkdir(parents=True)
    (old / "project.toml").write_text("name = %r\n" % name)
    os.symlink(os.path.relpath(str(folder), str(run / "work")), str(run / "work" / name))
    os.symlink(str(run), str(h / "runs" / wpid))
    registry.register({"name": name, "path": str(old), "root": wpid,
                       "created": "2026-12-05T00:00:00Z"}, str(h))
    sess = tmp_path / "u" / ".claude" / "projects" / rename.slug(str(run))
    sess.mkdir(parents=True)
    (sess / "s.jsonl").write_text("{}\n")
    return str(h), folder, wpid


def test_an_idle_project_moves_with_what_names_it(tmp_path, monkeypatch):
    h, folder, wpid = _project(tmp_path)
    monkeypatch.setenv("WPK_HOME", h)
    done, left = rename.pass_once(h)
    assert done["p"].startswith("moved (1 run links, 0 cards, 1 session folders)") and left == 0
    new = folder / ".wpk"
    assert registry.get("p", h)["path"] == str(new) and not (folder / ".work-packet").exists()
    assert os.readlink(os.path.join(h, "runs", wpid)) == str(new / "runs" / wpid)
    assert os.path.realpath(new / "runs" / wpid / "work" / "p") == str(folder)   # relative: still good
    excl = (folder / ".git" / "info" / "exclude").read_text().split()
    assert "/.wpk" in excl and "/.work-packet" not in excl and "/p.wp.md" in excl
    assert subprocess.run(["git", "-C", str(folder), "status", "--porcelain"],
                          capture_output=True, text=True).stdout == ""
    base = tmp_path / "u" / ".claude" / "projects"
    assert (base / rename.slug(str(new / "runs" / wpid)) / "s.jsonl").exists()
    assert rename.pass_once(h) == ({}, 0)


def test_a_project_with_a_live_step_waits(tmp_path, monkeypatch):
    h, folder, wpid = _project(tmp_path)
    monkeypatch.setenv("WPK_HOME", h)
    lease = folder / ".work-packet" / "runs" / wpid / ".lease"
    lease.write_text(json.dumps({"host": socket.gethostname(), "pid": os.getpid(),
                                 "expires": "2999-01-01T00:00:00Z", "step": 1}))
    done, left = rename.pass_once(h)
    assert done["p"].startswith("waiting: a step holds") and left == 1
    assert (folder / ".work-packet").is_dir()
    lease.write_text(json.dumps({"host": socket.gethostname(), "pid": os.getpid(),
                                 "expires": "2000-01-01T00:00:00Z", "step": 1}))
    assert rename.pass_once(h)[0]["p"].startswith("moved")


def test_a_project_someone_is_working_in_waits(tmp_path, monkeypatch):
    h, folder, wpid = _project(tmp_path)
    monkeypatch.setenv("WPK_HOME", h)
    monkeypatch.chdir(folder / ".work-packet" / "runs" / wpid)
    assert rename.pass_once(h)[0]["p"].startswith("waiting: in use by pid %d" % os.getpid())


def test_both_names_present_is_left_for_a_person(tmp_path, monkeypatch):
    h, folder, _ = _project(tmp_path)
    monkeypatch.setenv("WPK_HOME", h)
    (folder / ".wpk").mkdir()
    assert rename.pass_once(h)[0]["p"].startswith("skipped: both")
    probs = [i.msg for i in check.check(home=h).issues]
    assert any("still at .work-packet" in m and ".wpk exists too" in m for m in probs)


def test_a_move_cut_short_is_finished(tmp_path, monkeypatch):
    h, folder, _ = _project(tmp_path)
    monkeypatch.setenv("WPK_HOME", h)
    os.rename(folder / ".work-packet", folder / ".wpk")     # renamed; the entry wasn't saved
    assert rename.pass_once(h)[0]["p"].startswith("moved")
    assert registry.get("p", h)["path"] == str(folder / ".wpk")


def test_an_unmoved_project_still_works_as_the_packet_layout(tmp_path):
    old = str(tmp_path / "f" / ".work-packet")
    assert layout.is_packet_layout(old)
    assert layout.runs_dir(old) == old + "/runs"
    assert layout.packet_folder(old) == str(tmp_path / "f")


def test_config_names_the_new_home(tmp_path, monkeypatch):
    h, _, _ = _project(tmp_path)
    monkeypatch.setenv("WPK_HOME", h)
    cfg = os.path.join(h, "config.toml")
    with open(cfg, "w") as fp:
        fp.write('[sched]\nnode_env = "export WPK_HOME=$HOME/.work-packet PATH=/x:$PATH"\n')
    assert any("names .work-packet" in i.msg for i in check.check(home=h).issues)
    rename.pass_once(h)
    assert "WPK_HOME=$HOME/.wpk " in open(cfg).read()
    assert not rename.rewrite_config(h)


def test_a_resumed_step_on_another_host_finds_its_sessions(tmp_path):
    base = tmp_path / "u" / ".claude" / "projects"
    old_run = "/packets/x/.work-packet/runs/abc"
    (base / rename.slug(old_run)).mkdir(parents=True)
    env = {"HOME": str(tmp_path / "u")}
    assert rename.session_dir_for("/packets/x/.wpk/runs/abc", env)
    assert (base / rename.slug("/packets/x/.wpk/runs/abc")).is_dir()
    assert not rename.session_dir_for("/packets/x/.wpk/runs/abc", env)   # once
    assert not rename.session_dir_for("/elsewhere/runs/abc", env)


def test_an_entry_whose_folder_is_gone_does_not_keep_the_loop_going(tmp_path, monkeypatch):
    import shutil
    h, folder, _ = _project(tmp_path)
    monkeypatch.setenv("WPK_HOME", h)
    shutil.rmtree(folder / ".work-packet")
    done, left = rename.pass_once(h)
    assert done["p"].startswith("skipped:") and left == 0
