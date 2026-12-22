"""guard.py: agents do not push to branches with an open pull request
(docs/sub-packets.md §5). Nothing here reaches GitHub or a real remote."""

import json
import os
import subprocess
import sys

import pytest

from work_packet import bghook, cli, deliver, guard, registry
from work_packet.harness import claude

UP, FORK = "https://github.com/up/tool", "https://github.com/me/tool.git"


def git(folder, *args, env=None):
    return subprocess.run(["git", "-C", str(folder)] + list(args), capture_output=True,
                          text=True, env=env)


@pytest.fixture
def rules(monkeypatch, tmp_path):
    """The rules file, GitHub with one open pull request (branch ``pr``), a git
    config of its own, and no agent in the environment."""
    h = registry.home()
    os.makedirs(h, exist_ok=True)
    with open(os.path.join(h, "guard.toml"), "w") as fp:
        fp.write('[[repo]]\nupstream = "up/tool"\nforks = ["Me/tool"]\n')
    asked = []

    def fetch(path):
        asked.append(path)
        return [{"number": 7}] if path.endswith("head=me:pr") else []
    monkeypatch.setattr(guard, "_fetch", fetch)
    for k in guard.AGENT_ENV:
        monkeypatch.delenv(k, raising=False)
    cfg = tmp_path / "gitconfig"
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    return asked


def clone(path, branch="plain", origin=FORK, upstream=UP):
    path.mkdir()
    git(path, "init", "-q", "-b", branch)
    git(path, "commit", "-q", "--allow-empty", "-m", "x")
    git(path, "remote", "add", "origin", origin)
    if upstream:
        git(path, "remote", "add", "upstream", upstream)
    return path


def refused(cmd, cwd):
    return guard.hook({"tool_input": {"command": cmd}, "cwd": str(cwd)})


def test_slugs():
    for u in (UP, UP + ".git", UP + "/", "git@github.com:up/tool.git", "https://x@github.com/Up/Tool",
              "ssh://git@github.com/up/tool.git", "ssh://git@ssh.github.com:443/up/tool"):
        assert guard.slug(u) == "up/tool", u
    assert guard.slug("ssh://git@forge.example:222/up/tool") is None
    assert guard.slug("https://github.com/up/tool-bin") == "up/tool-bin"


def test_push_from_a_pr_branch(rules, tmp_path):
    c = clone(tmp_path / "c", "pr")
    for cmd in ("git push", "git push origin", "git push -u origin pr", "git push origin HEAD",
                "git push origin plain:pr", "git push -f origin +pr", "git push origin :pr",
                "git push origin plain pr", "git push origin refs/heads/pr 2>&1 | tail -3",
                "make && X=1 git --no-pager push > log 2>&1", "if ! git push; then echo; fi",
                "git commit -m \"it's done\" && git push", "(git push)", "timeout 60 git push",
                "git push --delete origin pr", "git push %s pr" % FORK, "/usr/bin/git push",
                "cd %s && git push" % c, "git -C %s push" % c, "git push \\\n  origin pr"):
        why = refused(cmd, c)
        assert why and "up/tool#7" in why, cmd
    assert "up/tool#7" in refused("cd c && git push", tmp_path)
    assert "up/tool#7" in refused("git -C c push", tmp_path)


def test_other_pushes_pass(rules, tmp_path):
    c = clone(tmp_path / "c", "plain")
    for cmd in ("git push", "git push -u origin plain", "git push origin HEAD:other",
                "git push origin v1:refs/tags/v1", "git status", "git commit -m 'push pr'",
                "echo git push origin pr", "git pull", "git stash push -m x"):
        assert refused(cmd, c) is None, cmd
    o = clone(tmp_path / "o", "pr", "https://github.com/me/tool-bin", None)
    rules.clear()
    for cmd in ("git push", "git push --all", "git push --no-verify", "git push $R $B",
                "gh pr create --fill", "gh pr merge 3"):
        assert refused(cmd, o) is None, cmd
    assert rules == []                      # an unguarded repo asks GitHub nothing


def test_heredoc_text_is_not_a_command(rules, tmp_path):
    c = clone(tmp_path / "c", "pr")
    text = "`wpk guard allow x`\n`git push`\ngh pr create\n"
    for cmd in ("cat > a.md <<'E'\n%sE\n" % text, "python3 - <<\"E\"\n%sE" % text,
                "git commit -F - <<'E'\n%sE\ngit status" % text, "cat <<'E' > a\nE\n"):
        assert refused(cmd, c) is None, cmd
    for cmd in ("bash <<'E'\n%sE\n" % text, "cat <<'E' | sh\ngit push\nE\n",
                "cat > a <<'E'\n%sE\ngit push" % text, "cat <<'E'\nx\nE\ngh pr create --fill",
                "cat <<'E' > a\nE\ngit push\ncat <<'E' > b\nE\n"):
        assert refused(cmd, c), cmd


def test_the_branch_it_tracks_counts(rules, tmp_path):
    c = clone(tmp_path / "c", "work")
    git(c, "config", "branch.work.remote", "origin")
    git(c, "config", "branch.work.merge", "refs/heads/pr")
    assert "up/tool#7" in refused("git push", c)


def test_upstream_is_never_pushed(rules, tmp_path):
    c = clone(tmp_path / "c")
    for cmd in ("git push upstream plain", "git push %s HEAD:x" % UP):
        assert "do not push to up/tool itself" in refused(cmd, c), cmd
    git(c, "remote", "set-url", "--add", "--push", "origin", UP)
    assert "itself" in refused("git push origin plain", c)


def test_unclear_or_bypassing_pushes_are_refused(rules, tmp_path):
    c = clone(tmp_path / "c")
    for cmd in ("git push --all", "git push --mirror", "git push origin 'refs/heads/*'",
                "git push origin $B", "git push $R plain", "cd $D && git push",
                "git push --no-verify", "git -c core.hooksPath=/dev/null push"):
        assert refused(cmd, c), cmd
    git(c, "checkout", "-q", "--detach")
    assert refused("git push", c)


def test_no_answer_is_a_refusal(rules, tmp_path, monkeypatch):
    c = clone(tmp_path / "c")

    def down(path):
        raise OSError("no network")
    monkeypatch.setattr(guard, "_fetch", down)
    assert "cannot tell whether" in refused("git push", c)
    monkeypatch.setattr(guard, "_fetch", lambda path: {"message": "rate limit"})
    assert "cannot tell whether" in refused("git push", c)
    monkeypatch.setattr(guard, "open_pulls", lambda *a: 1 / 0)
    assert "push guard failed" in refused("git push", c)


def test_a_broken_rules_file_refuses_and_none_guards_nothing(rules, tmp_path):
    c = clone(tmp_path / "c", "pr")
    p = os.path.join(registry.home(), "guard.toml")
    with open(p, "w") as fp:
        fp.write("[[repo]\n")
    assert "is not valid" in refused("git push", c)
    os.unlink(p)
    assert refused("git push", c) is None


def test_pull_requests(rules, tmp_path):
    c = clone(tmp_path / "c")
    for cmd in ("gh pr create --fill", "gh pr ready 7", "gh pr merge 7 --squash",
                "gh pr reopen 7", "gh pr update-branch 7", "gh pr -R up/tool create",
                "gh api repos/up/tool/pulls -f title=x -f head=me:plain -f base=main",
                "gh api -X PUT repos/up/tool/pulls/7/merge",
                "gh api -X PATCH repos/me/tool/git/refs/heads/pr -f sha=abc",
                "gh api graphql -f query='mutation{createPullRequest(input:{}){clientMutationId}}'"):
        assert refused(cmd, c), cmd
    assert refused("gh pr create -R up/tool --fill", tmp_path)
    assert refused("gh pr merge https://github.com/up/tool/pull/7", tmp_path)
    for cmd in ("gh pr view 7", "gh pr list -R up/tool", "gh pr checks 7", "gh run list",
                "gh pr comment 7 -b ready", "gh pr create -R me/tool --fill",
                "gh api repos/up/tool/pulls", "gh api 'repos/up/tool/pulls?state=open'",
                "gh api repos/up/tool/issues/7/comments -f body=x"):
        assert refused(cmd, c) is None, cmd


def test_the_owner_lets_one_through(rules, tmp_path, monkeypatch, capsys):
    c = clone(tmp_path / "c", "pr")
    monkeypatch.chdir(c)
    assert cli.main(["guard", "allow"]) == 0
    assert refused("git push", c) is None           # the Bash hook only looks
    guard.pre_push(FORK, ["refs/heads/pr a refs/heads/pr b"])       # git's uses it
    assert refused("git push", c)
    assert cli.main(["guard", "allow", "--pr"]) == 0
    assert refused("gh pr ready 7", c) is None and refused("gh pr ready 7", c)
    guard.allow("pr")
    monkeypatch.setattr(guard, "GRANT_S", -1)
    guard.allow("pr")
    assert refused("git push", c)                   # out of time
    monkeypatch.setenv("CLAUDECODE", "1")
    assert cli.main(["guard", "allow", "pr"]) != 0
    assert "only the owner" in refused("env -u CLAUDECODE wpk guard allow pr", c)


def test_steps_are_guarded_without_deliver(rules, tmp_path):
    """The hook every step runs, as the harness runs it."""
    c = clone(tmp_path / "c", "pr")

    def step(cmd):
        return subprocess.run([sys.executable, claude.BGHOOK], capture_output=True, text=True,
                              input=json.dumps({"tool_input": {"command": cmd}, "cwd": str(c)}))
    p = step("git push upstream pr")
    assert p.returncode == 2 and "do not push to up/tool itself" in p.stderr
    assert step("git status").returncode == 0
    assert bghook.pushes({"tool_input": {"command": "git push"}})


def test_install_status_remove(rules, tmp_path, monkeypatch):
    claude_dir = tmp_path / "claude"
    claude_dir.mkdir()
    mine = {"model": "opus", "hooks": {"SessionStart": [{"hooks": []}],
                                       "PreToolUse": [{"matcher": "Edit", "hooks": []}]}}
    (claude_dir / "settings.json").write_text(json.dumps(mine))
    before = (tmp_path / "gitconfig").read_text()
    c = clone(tmp_path / "c", "pr", "git@github.com:me/tool.git")
    o = clone(tmp_path / "o", "pr", "https://github.com/me/tool-bin", None)
    assert cli.main(["guard", "install"]) == 0 and cli.main(["guard", "install"]) == 0
    st = guard.status()
    assert st["git"] and st["claude"]
    assert git(c, "config", "core.hooksPath").stdout.strip()
    assert not git(o, "config", "core.hooksPath").stdout
    got = json.loads((claude_dir / "settings.json").read_text())
    assert got["model"] == "opus" and len(got["hooks"]["PreToolUse"]) == 2
    assert (tmp_path / "gitconfig").read_text().count("[includeIf") == 8
    guard.remove()
    assert json.loads((claude_dir / "settings.json").read_text()) == mine
    assert (tmp_path / "gitconfig").read_text() == before
    st = guard.status()
    assert not st["git"] and not st["claude"]


def test_git_runs_the_hook_for_agents_only(rules, tmp_path):
    """A real push, to a folder on disk that git is told is up/tool's URL."""
    c = clone(tmp_path / "c", "plain")
    bare = tmp_path / "bare.git"
    git(tmp_path, "init", "-q", "--bare", str(bare))
    guard.install()
    ran = tmp_path / "ran"
    own = c / ".git" / "hooks" / "pre-push"
    own.parent.mkdir(exist_ok=True)
    own.write_text("#!/bin/sh\ncat > %s\n" % ran)
    own.chmod(0o755)
    # git hands the hook the URL it pushes to, so stand a script in for the check
    hook = os.path.join(guard._dir(), "hooks", "pre-push")
    text = open(hook).read()
    assert "guard.py" in text
    fake = tmp_path / "check"
    fake.write_text("#!/bin/sh\ncat >&2; exit 1\n")
    fake.chmod(0o755)
    with open(hook, "w") as fp:
        fp.write(text.replace(guard._cmd(), str(fake)))
    git(c, "remote", "add", "disk", str(bare))
    env = {k: v for k, v in os.environ.items() if k not in guard.AGENT_ENV}
    git(c, "config", "alias.p", "push")
    r = git(c, "p", "disk", "plain", env=dict(env, CLAUDECODE="1"))
    assert r.returncode and "refs/heads/plain" in r.stderr and not ran.exists()
    r = git(c, "push", "disk", "plain", env=env)
    assert r.returncode == 0, r.stderr
    assert "refs/heads/plain" in ran.read_text()        # the clone's own hook still runs


def test_pre_push_as_git_calls_it(rules):
    p = [sys.executable, guard.__file__, "pre-push", "up"]
    r = subprocess.run(p + [UP], input="refs/heads/a 1 refs/heads/a 2\n", capture_output=True,
                       text=True)
    assert r.returncode == 1 and "do not push to up/tool itself" in r.stderr
    r = subprocess.run(p + ["https://github.com/me/other"], capture_output=True, text=True,
                       input="refs/heads/a 1 refs/heads/a 2\n")
    assert r.returncode == 0


def test_delivery_by_itself_is_held_and_yours_is_not(rules, tmp_path, monkeypatch):
    c = clone(tmp_path / "c", "pr")
    pushed = []
    real = deliver._git

    def fake(folder, *args):
        if args[0] == "push":
            pushed.append(args)
            return ""
        return real(folder, *args)
    monkeypatch.setattr(deliver, "_git", fake)
    with pytest.raises(deliver.DeliverError, match="up/tool#7"):
        deliver.push(str(c), {"base": "main"}, by="deliver")
    assert not pushed
    deliver.push(str(c), {"base": "main"}, by="matt")
    assert len(pushed) == 1


def test_an_automatic_pull_request_is_held(rules, tmp_path, monkeypatch):
    from work_packet import pr
    c = clone(tmp_path / "c")
    monkeypatch.setattr(registry, "get", lambda n, h=None: {"name": n, "path": str(c)})
    monkeypatch.setattr(pr, "target", lambda e, h=None: {
        "forge": "github", "repo": "up/tool", "branch": "plain", "base": "main",
        "folder": str(c), "origin": {}})
    monkeypatch.setattr(pr, "check", lambda t: 1)
    monkeypatch.setattr(pr, "title_and_body", lambda e, t: ("t", "b"))
    with pytest.raises(pr.PRError, match="do not open or change pull requests"):
        pr.open_pr("x", by="watch")
