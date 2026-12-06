"""Task templates on the dash's New packet page (docs/dash-tasks.md §3.1)."""

import html
import json
import os

from work_packet import registry, templates
from work_packet.tomlio import load_toml

from test_setup import home, source                            # noqa: F401
from test_starters import _guarded, _job_events
from test_templates import FIX, GOOD, _board, _fix, _repo_config, _write, package  # noqa: F401


def _client():
    import warnings
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    from starlette.testclient import TestClient
    from work_packet.dash.app import create_app
    return TestClient(create_app())


def _row(page):
    """The Templates row's links: [(href, text)]."""
    if 'class="tabs tpl-row"' not in page:
        return []
    nav = page.split('class="tabs tpl-row"')[1].split("</nav>")[0]
    return [(html.unescape(a.split('href="')[1].split('"')[0]),
             a.split(">", 1)[1].split("</a>")[0])
            for a in nav.split("<a ")[1:]]


def _titles(page):
    return [t.split(" <span")[0] for _, t in _row(page)]


def test_templates_row_is_the_boards(home):
    c = _client()
    assert 'class="tabs tpl-row"' not in c.get("/new").text     # none: no row
    _write(templates.global_dir(), "g", GOOD.replace("regress-test", "g")
           .replace("Reproduce a bug as a regression test", "Global one"))
    _board("vl")
    _write(templates.board_dir("vl"), "b", GOOD.replace("regress-test", "b")
           .replace("Reproduce a bug as a regression test", "Board one"))
    assert _titles(c.get("/new").text) == ["Global one"]
    page = c.get("/new?board=vl").text
    assert _titles(page) == ["Board one", "Global one"]
    assert ("/new?template=b&board=vl") in [h for h, _ in _row(page)]
    assert 'class="tsrc">board<' in page
    # the board's wins by name
    _write(templates.board_dir("vl"), "g", GOOD.replace("regress-test", "g")
           .replace("Reproduce a bug as a regression test", "Board g"))
    assert _titles(c.get("/new?board=vl").text) == ["Board one", "Board g"]
    assert _titles(c.get("/new").text) == ["Global one"]
    # a board's template is not offered on another board
    r = c.get("/new?template=b")
    assert r.status_code == 404 and "no template &#39;b&#39; on board main" in r.text


def test_packaged_template_has_its_badge(home, package, tmp_path):
    d = str(tmp_path / "pkg")
    _write(d, "p", GOOD.replace("regress-test", "p"))
    package({"acme": lambda: [d]})
    page = _client().get("/new").text
    assert _titles(page) == ["Reproduce a bug as a regression test"]
    assert 'class="tsrc">package acme<' in page
    assert "[asks: issue, fix]" in page


def test_broken_template_is_listed_and_the_page_works(home):
    _write(templates.global_dir(), "ok", GOOD.replace("regress-test", "ok"))
    _write(templates.global_dir(), "bad", "---\nparams: [\n---\nbody\n")
    r = _client().get("/new")
    assert r.status_code == 200 and len(_row(r.text)) == 1
    assert "Template did not load:" in r.text and "bad.wpt.md" in r.text


def test_form_has_a_control_per_param(home):
    _fix(home)
    page = _client().get("/new?template=fix").text
    form = page.split('id="new-form"')[1].split("</form>")[0]
    assert 'data-starter="template:fix"' in page
    assert '<input type="hidden" name="starter" value="template:fix">' in form
    # repo: searched; int: numeric; bool: a checkbox, checked by default, and its "no"
    assert 'name="repo"' in form and 'data-search="repo"' in form
    assert 'inputmode="numeric" id="f-issue" name="issue"' in form
    assert '<input type="checkbox" id="f-tests" name="tests" value="yes" checked>' in form
    assert '<input type="hidden" name="tests" value="no">' in form
    # choice: a select, the default first
    sel = form.split('id="f-area"')[1].split("</select>")[0]
    assert '<option value="">core (the default)</option>' in sel and '>sim</option>' in sel
    # a default using earlier params is a placeholder, not a value
    assert 'placeholder="wpk/issue-{{ issue }}"' in form
    # required ones marked; the base fields are still there
    assert 'Repo <span class="muted" title="required">*</span>' in form
    assert 'Issue <span class="muted" title="required">*</span>' in form
    for k in ("name", "dir", "objective"):
        assert 'name="%s"' % k in form
    assert "the template&#39;s prompt" in form


def test_preview_renders_the_recipe(home, source, tmp_path):
    _repo_config(source)
    _fix(home)
    c = _client()
    page = c.post("/new", data={"starter": "template:fix", "repo": "@dvs", "issue": "12",
                                "tests": "no", "dir": str(tmp_path), "name": "",
                                "objective": "", "action": "preview"}).text
    assert 'id="create-form"' in page, page
    assert 'value="dvs-12"' in page                       # the template's name
    assert "wpk/issue-12" in page                         # its branch
    assert "input state/why.md" in page
    assert "Fix issue #12 in dvs (core)." in page          # the objective, from the body
    assert "Add a regression test first." not in page      # tests=no
    assert '<input type="hidden" name="starter" value="template:fix">' in page
    r = json.loads(html.unescape(page.split('name="recipe" value="')[1].split('"')[0]))
    assert r["origin"]["template"] == "fix"          # kind stays the starter's (repo)
    # missing required params: an error on the page, not a 500
    r = c.post("/new", data={"starter": "template:fix", "repo": "@dvs", "issue": "",
                             "dir": str(tmp_path), "action": "preview"})
    assert r.status_code == 200 and "Issue: required" in r.text
    r = c.post("/new", data={"starter": "template:fix", "repo": "@dvs", "issue": "x",
                             "dir": str(tmp_path), "action": "preview"})
    assert r.status_code == 200 and "issue: a whole number" in r.text


def test_preview_notes_setup_commands(home, tmp_path):
    _write(templates.global_dir(), "s", "---\nstarter: folder\nrecipe: {hold: true}\n"
           "setup:\n  run: [make prep]\n---\nWork.\n")
    page = _client().post("/new", data={"starter": "template:s", "name": "s1",
                                        "dir": str(tmp_path), "action": "preview"}).text
    assert "setup commands (make prep); wpk does not run them yet" in page
    assert "held for setup" in page


def test_create_as_a_job_makes_the_packet(home, source, tmp_path):
    _repo_config(source)
    _fix(home)
    c, token, base = _guarded()
    hdr = {"origin": base, "x-csrf-token": token, "accept": "application/json"}
    with c:
        page = c.post("/new", data={"starter": "template:fix", "repo": "@dvs", "issue": "7",
                                    "dir": str(tmp_path / "t"), "action": "preview",
                                    "csrf": token}, headers={"origin": base}).text
        recipe = html.unescape(page.split('name="recipe" value="')[1].split('"')[0])
        form = {"starter": "template:fix", "recipe": recipe, "name": "dvs-7",
                "objective": "Fix it.\n", "action": "create", "clone_tool": "git",
                "csrf": token}
        r = c.post("/new", data=form, headers=hdr)
        assert r.status_code == 200, r.text
        got = _job_events(c, token, base, r.json()["ws"])
        assert got[-1]["ok"], got[-1]
    e = registry.get("dvs-7")
    o = load_toml(os.path.join(e["path"], "project.toml"))["origin"]
    assert o["template"] == "fix"
    with open(os.path.join(e["path"], "runs", e["root"], "state", "why.md")) as fp:
        assert fp.read() == "Issue 7 on main\n"
    from work_packet.packet import Packet
    meta, _ = Packet(os.path.join(e["path"], "runs", e["root"])).load_status()
    assert meta["state"] == "PAUSED"                     # held: not handed to the runner


def test_create_without_preview(home, source, tmp_path):
    _repo_config(source)
    _fix(home)
    r = _client().post("/new", data={"starter": "template:fix", "repo": "@dvs", "issue": "3",
                                     "tests": "yes", "dir": str(tmp_path)},
                       follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/p/dvs-3?"), \
        r.headers["location"]


def test_search_in_a_repo_param_is_the_clone_starters(home, source):
    _repo_config(source)
    _fix(home)
    c = _client()
    want = c.get("/new/search?starter=clone&field=clone&q=dv").json()
    got = c.get("/new/search?starter=template:fix&field=repo&q=dv").json()
    assert got == want and any(x["value"] == "@dvs" for x in got["choices"])
    assert c.get("/new/search?starter=template:fix&field=issue&q=").json() == {
        "choices": []}                                  # an int, not searched
    assert c.get("/new/search?starter=template:nope&field=repo&q=").status_code == 400
