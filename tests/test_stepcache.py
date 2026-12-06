"""Finished steps are read once (stepcache.py, docs/dash-scan-plan.md A)."""

import json
import os

import pytest

from work_packet import frontmatter, stats, stepcache
from work_packet.dash import data
from work_packet.packet import Packet


@pytest.fixture
def pkt(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("WPK_HOME", str(h))
    p = Packet(str(tmp_path / "proj" / "runs" / "01JB0000000000000000000000"))
    os.makedirs(p.steps_dir)
    with open(p.journal_path, "w"):
        pass
    _step(p, 1, summary="first\n")
    _step(p, 2, summary="second\n")
    _step(p, 3)                                     # running: no summary yet
    _status(p, 2)
    return p


def _status(p, n):
    with open(p.status_path, "w") as fp:
        fp.write(frontmatter.dump({"state": "RUNNABLE", "step": n}, ""))


def _step(p, n, summary=None, failed=None):
    d = p.step_dir(n, failed)
    os.makedirs(d)
    meta = {"step": n, "attempt": failed or 1, "cost_usd": 0.5, "start": "2026-12-05T10:00:00Z",
            "end": "2026-12-05T10:05:00Z", "tokens": {"output_tokens": 7, "thinking_tokens": 0},
            "context": {"cache_breaks": 0}, "quota": None}
    if failed:
        meta["failed"] = "boom"
    with open(os.path.join(d, "meta.json"), "w") as fp:
        json.dump(meta, fp)
    if summary is not None:
        with open(os.path.join(d, "summary.md"), "w") as fp:
            fp.write(summary)
    return d


def _home():
    return os.environ["WPK_HOME"]


def test_a_finished_step_is_read_once_and_a_running_one_every_time(pkt):
    first = {s["n"]: s for s in data.steps(pkt)}
    assert first[1]["summary"] == "first" and first[3]["outcome"] == "running"
    d1, d3 = pkt.step_dir(1), pkt.step_dir(3)
    with open(os.path.join(d1, "summary.md"), "w") as fp:       # not looked at again
        fp.write("changed\n")
    with open(os.path.join(d3, "summary.md"), "w") as fp:       # the running one is
        fp.write("third\n")
    again = {s["n"]: s for s in data.steps(pkt)}
    assert again[1]["summary"] == "first"
    assert again[3]["outcome"] == "committed" and again[3]["summary"] == "third"
    assert stepcache.get(_home(), "board", d3) is None          # not final: step 3 > status


def test_a_failed_attempt_is_kept_once_marked(pkt):
    d = _step(pkt, 3, failed=1)
    s = [x for x in data.steps(pkt) if x["outcome"] == "failed"][0]
    assert stepcache.get(_home(), "board", d)["n"] == 3 and s["n"] == 3
    st = [x for x in stats.packet_steps("p", pkt) if x.failed]
    assert st and stepcache.get(_home(), "stats", d).failed


def test_the_cache_outlives_the_process_in_board_db(pkt):
    data.steps(pkt)
    stats.packet_steps("p", pkt)
    assert os.path.isfile(os.path.join(_home(), "board.db"))
    stepcache.clear()                                           # a restarted wpkd
    os.unlink(os.path.join(pkt.step_dir(1), "summary.md"))      # it would read this...
    assert {s["n"]: s for s in data.steps(pkt)}[1]["summary"] == "first"   # ...but doesn't
    assert stepcache.get(_home(), "stats", pkt.step_dir(2)).step == 2


def test_the_sweep_drops_a_folder_that_changed_or_went(pkt):
    import shutil
    import time
    data.steps(pkt)
    time.sleep(0.01)
    with open(os.path.join(pkt.step_dir(1), "summary.md.tmp"), "w") as fp:
        fp.write("x")
    os.replace(os.path.join(pkt.step_dir(1), "summary.md.tmp"),      # an atomic rewrite
               os.path.join(pkt.step_dir(1), "summary.md"))
    shutil.rmtree(pkt.step_dir(2))
    assert stepcache.sweep(_home()) == 2
    assert {s["n"]: s for s in data.steps(pkt)}[1]["summary"] == "x"


def test_off_the_state_host_the_cache_is_memory_only(pkt):
    with open(os.path.join(_home(), "config.toml"), "w") as fp:
        fp.write('[home]\nstate_host = "elsewhere"\n')
    assert data.steps(pkt)[0]["summary"] == "first"
    assert stepcache.get(_home(), "board", pkt.step_dir(1)) is not None
    assert not os.path.exists(os.path.join(_home(), "board.db"))
