"""What a step's job had and used, and what the next one gets (docs/step-compute-plan.md)."""

import json
import os
from types import SimpleNamespace

import pytest

from work_packet import bghook, profiles, prompt, schema
from work_packet.sched import compute, config as sconfig, queue

SIZES = {"look": {"cpus": 1, "mem": "2G"}, "c2": {"cpus": 2, "mem": "6G"},
         "c4": {"cpus": 4, "mem": "12G"}, "c8-fast": {"cpus": 8, "mem": "24G", "constraint": "fast"},
         "c8": {"cpus": 8, "mem": "24G"}, "c16": {"cpus": 16, "mem": "24G"}}


@pytest.fixture
def cfg():
    return sconfig.load(raw={"sched": {"default_size": "c2", "step_cpus": 8, "sizes": SIZES}})


def job(**kw):
    return dict({"step": 1, "cpus": 2, "mem_mb": 6144, "wall_s": 1000, "cpu_s": 900,
                 "cmd_s": 800, "peak_mb": 1000}, **kw)


def test_any_project_may_ask_for_sizes_up_to_step_cpus(cfg):
    assert sconfig.allowed_sizes(cfg, None) == ["c2", "look", "c4", "c8-fast", "c8"]
    assert sconfig.allowed_sizes(cfg, ["c16"])[0] == "c16"
    cfg["step_cpus"] = 0
    assert sconfig.allowed_sizes(cfg, None) == ["c2"]
    assert schema.validate_sched({"step_cpus": -1})


def test_pick(cfg):
    ok = sconfig.allowed_sizes(cfg, None)
    assert compute.pick(cfg, ok, {"cpus": 1}) == (None, None)          # not `look`: the usual size
    assert compute.pick(cfg, ok, {"cpus": 1, "mem": "16G"}) == (None, 16384)
    assert compute.pick(cfg, ok, {"cpus": 3}) == ("c4", None)
    assert compute.pick(cfg, ok, {"cpus": 8}) == ("c8", None)          # not the one tied to a node
    assert compute.pick(cfg, ok, {"cpus": 64}) == ("c8", None)         # the largest allowed
    assert compute.pick(cfg, ["c2"], {"cpus": 8}) == (None, None)


def test_memory_goes_up_after_a_kill_and_stays(cfg):
    rec = compute.ended({}, job(oom=True), cfg)
    assert rec["mem_mb"] == 12288
    z = compute.with_memory(sconfig.size(cfg, "c2"), cfg, rec)
    assert (z.name, z.cpus, z.mem_mb) == ("c2", 2, 12288)              # memory alone
    rec = compute.ended(rec, job(mem_mb=12288, peak_mb=11000), cfg)
    assert rec["mem_mb"] == 12288
    rec = compute.ended(rec, job(mem_mb=12288, oom=True), cfg)
    rec = compute.ended(rec, job(mem_mb=24576, oom=True), cfg)
    assert rec["mem_mb"] == 24576                                      # the largest size's


def test_a_peak_at_the_limit_is_not_a_kill(cfg):
    assert "mem_mb" not in compute.ended({}, job(peak_mb=6144), cfg)


def test_memory_comes_down_after_calm_steps(cfg):
    rec = {"mem_mb": 24576, "calm": 0}
    for _ in range(9):
        rec = compute.ended(rec, job(mem_mb=24576), cfg)
    assert compute.ended(rec, job(mem_mb=24576, peak_mb=None), cfg)["calm"] == 0
    assert compute.ended(rec, job(mem_mb=24576, peak_mb=6144), cfg)["calm"] == 0
    rec = compute.ended(rec, job(mem_mb=24576), cfg)
    assert rec["mem_mb"] == 12288
    for _ in range(10):
        rec = compute.ended(rec, job(mem_mb=12288), cfg)
    assert "mem_mb" not in rec                                         # back to the default


def test_asked_for_memory_is_capped_and_never_lowers(cfg):
    c8, c2 = sconfig.size(cfg, "c8"), sconfig.size(cfg, "c2")
    assert compute.with_memory(c2, cfg, {}, 10 ** 6).mem_mb == 24576
    assert compute.with_memory(c8, cfg, {"mem_mb": 12288}, 1024) == c8
    bare = sconfig.Size("x", 2)
    assert compute.with_memory(bare, cfg, {"mem_mb": 12288}) == bare


def test_idle_steps_end_a_bigger_size(cfg, monkeypatch):
    idle = job(cpus=8, cpu_s=900)
    rec = compute.ended(compute.ended({}, idle, cfg), idle, cfg)
    assert compute.is_idle(rec)
    assert not compute.is_idle(compute.ended(rec, job(cpus=8, cpu_s=5000), cfg))
    assert not compute.is_idle(compute.ended(rec, job(), cfg))         # ran at the default: ask again
    assert compute.ended({"idle": 1}, job(cpus=8, cpu_s=5, cmd_s=20), cfg)["idle"] == 1

    due = SimpleNamespace(project="a", wpid="w", path="", state="RUNNABLE", due="", next_size="c8",
                          next_mem=None)
    monkeypatch.setattr(queue.scheduler, "due", lambda es, now: [due])
    monkeypatch.setattr(queue.compute, "load", lambda w, h=None: rec)
    projs = {"a": queue.Project("a", {}, ["c2", "c8"])}
    it = queue.build([], cfg, None, projs)[0]
    assert (it.size.name, it.size_from) == ("c2", "default") and "hardly used" in it.notes[0]
    projs["a"].entry["size"] = "c8"                                    # a person's choice stands
    assert queue.build([], cfg, None, projs)[0].size.name == "c8"
    monkeypatch.setattr(queue.compute, "load", lambda w, h=None: {})
    due.next_mem = 9000
    assert queue.build([], cfg, None, projs)[0].size.name == "c8"


def test_command_times(tmp_path):
    def ev(typ, sec, *blocks, **kw):
        return json.dumps(dict({"type": typ, "timestamp": "2026-12-23T10:%02d:%02d.000Z" % divmod(sec, 60),
                                "message": {"content": list(blocks)}}, **kw))

    def use(i, cmd, name="Bash"):
        return {"type": "tool_use", "id": i, "name": name, "input": {"command": cmd}}

    def res(i):
        return {"type": "tool_result", "tool_use_id": i}
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join([
        '{"type": "system"}', "junk",
        ev("assistant", 0, use("a", "make `x`\n all"), use("b", "sleep")),
        ev("user", 100, res("a")), ev("user", 130, res("b")),          # at once: 130 s, not 230
        ev("assistant", 150, use("c", "", "Read")), ev("user", 160, res("c")),
        ev("assistant", 200, use("d", "sub"), parent_tool_use_id="q"),
        ev("user", 900, res("d"), parent_tool_use_id="q")]))
    assert compute.command_times(str(p)) == {"cmd_s": 130.0, "longest": {"s": 130.0, "cmd": "sleep"}}
    assert compute.command_times(str(tmp_path / "none")) == {}


def test_the_longest_command_is_named_without_its_setup():
    assert compute._short("cd /a/b; export PATH=$PWD/bin:$PATH X=1\n. env.sh && A=2; make -j8 sim") == "make -j8 sim"
    assert compute._short("cd /a/b") == "cd /a/b"
    assert compute._short("FOO=1 make `x`") == "FOO=1 make 'x'"
    assert len(compute._short("x" * 300)) == compute.CMD_CHARS


def test_prompt_section(cfg):
    assert prompt.compute_section(None, {}) == ""
    rec = {"last": job(cpus=8, cpu_s=800, wall_s=7560, cmd_s=6426, oom=True,
                       longest={"s": 1440, "cmd": "pytest tests/e2e"})}
    text = prompt.compute_section((2, 12288), rec, claim={"cpus": 8, "why": "six sims"})
    assert "2 CPUs and 12G" in text and "ran out of memory at 6G" in text and "has more" in text
    assert "2.1 h, 85% of it waiting" in text and "0.1 of its 8 CPUs" in text
    assert "24 min: `pytest tests/e2e`" in text and "six sims" in text
    text = prompt.compute_section((2, 24576), {"idle": 2, "last": job(mem_mb=24576, oom=True)},
                                  asked=8, cap_mb=24576)
    assert "fewer than the 8" in text and "the most wpk gives" in text


def test_memento_field():
    def bad(v):
        return [p.field for p in schema.validate_memento({"resume": "now", "compute": v}, "go")]
    assert bad({"cpus": 8, "mem": "16G", "why": "six sims"}) == []
    assert bad({"mem": "16G"}) == ["compute.cpus"]
    assert bad({"cpus": 2, "mem": "lots"}) == ["compute.mem"]
    assert bad(8) == ["compute"]
    assert bad({"cpus": 2, "gpus": 1})


def test_a_command_past_the_deadline_is_refused():
    env = {"WPK_DEADLINE": "10000"}

    def late(ms, now):
        return bghook.late({"tool_input": {"command": "x", "timeout": ms}}, env, now)
    assert late(2700000, 10000 - 7200) is None
    assert "for 45 minutes" in late(2700000, 10000 - 1800) and "in 30" in late(2700000, 10000 - 1800)
    assert late(None, 9999) is None                                    # the short default
    assert bghook.late({"tool_input": {"timeout": 9e9}}, {}) is None   # not in a step


def test_opus_steps_may_run_longer():
    ps = profiles.load()
    for m in ("claude-opus-5-5", "claude-opus-5-6", "opus"):
        p = profiles.select(ps, "claude", m)
        assert (p.name, p.values["step_context_tokens"]) == ("claude-opus", 140000)
    assert profiles.select(ps, "claude", "claude-sonnet-5-6").name == "claude"


def test_commands_may_run_45_minutes(monkeypatch):
    from work_packet import harness
    monkeypatch.delenv("BASH_MAX_TIMEOUT_MS", raising=False)
    assert harness.get("claude").env(None)["BASH_MAX_TIMEOUT_MS"] == "2700000"
    monkeypatch.setenv("BASH_MAX_TIMEOUT_MS", "600000")
    assert harness.get("claude").env(None)["BASH_MAX_TIMEOUT_MS"] == "600000"
