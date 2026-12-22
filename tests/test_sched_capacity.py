"""``[sched] jobs = "auto"``: the nodes' room decides (docs/scheduler.md §5.6)."""

import json
import os

import pytest

from test_sched_queue import ctx, item, plan, wp
from test_sched_slurm import calls, config, home, new, rules  # noqa: F401 (home: a fixture)
from work_packet import clock, schema
from work_packet.sched import capacity, explain, jobs
from work_packet.sched.backends.slurm import Slurm, has_features, parse_node, placing
from work_packet.sched.config import Size
from work_packet.sched.dispatcher import Dispatcher

# As SLURM 25.11 prints it.
A = ("NodeName=a9550 Arch=x86_64 CoresPerSocket=16  CPUAlloc=12 CPUEfctv=32 CPUTot=32 CPULoad=5.80 "
     "AvailableFeatures=fast ActiveFeatures=fast Gres=(null) OS=Linux 6.8.0-151-generic #151-Ubuntu "
     "SMP  RealMemory=45056 AllocMem=36864 FreeMem=4363 Sockets=1 Boards=1 State=MIXED "
     "ThreadsPerCore=2 TmpDisk=0 Weight=1 Partitions=wpk  CfgTRES=cpu=32,mem=44G AllocTRES=cpu=12")
P = ("NodeName=p5810 Arch=x86_64 CoresPerSocket=14  CPUAlloc=2 CPUEfctv=28 CPUTot=28 CPULoad=0.05 "
     "AvailableFeatures=slow ActiveFeatures=slow Gres=(null) RealMemory=57344 AllocMem=2048 "
     "FreeMem=8976 State=MIXED ThreadsPerCore=2 Weight=10 Partitions=wpk ")
C2, C8 = Size("c2", 2, 6144), Size("c8", 8, 24576)
FAST8 = Size("c8-fast", 8, 24576, constraint="fast")


def cap(*lines, **slurm):
    b = Slurm({"slurm": dict({"partition": "wpk"}, **slurm)})
    return capacity.Capacity([parse_node(x) for x in lines], b.placement)


def test_parse_node():
    n = parse_node(A)
    assert (n.name, n.cpus, n.free_cpus, n.mem_mb, n.free_mem_mb) == ("a9550", 32, 20, 45056, 8192)
    assert n.up and n.threads == 2 and n.weight == 1
    assert n.features == ("fast",) and n.partitions == ("wpk",)
    assert parse_node("") is None


@pytest.mark.parametrize("state,up", [
    ("IDLE", True), ("MIXED", True), ("ALLOCATED", True), ("MIXED+PLANNED", True),
    ("IDLE+CLOUD+POWERED_DOWN", True), ("IDLE*", False), ("DOWN*", False),
    ("MIXED+DRAIN", False), ("IDLE+DRAIN", False), ("DRAINED", False),
    ("IDLE+NOT_RESPONDING", False), ("IDLE+MAINT+RESERVED", False)])
def test_node_state(state, up):
    assert parse_node(P.replace("State=MIXED", "State=" + state)).up is up


def test_counts_whole_nodes_not_totals():
    c = cap(A, P)
    n = 0
    while c.take(C2):
        n += 1
    assert n == 1 + 9                       # memory: 8G on a9550, 54G on p5810
    # 12 CPUs are free on each of two nodes: 24 in all, but no 16
    half = [x.replace("CPUAlloc=12", "CPUAlloc=20").replace("CPUAlloc=2 ", "CPUAlloc=16 ")
            for x in (A, P)]
    assert not cap(*half).fits(Size("big", 16))
    assert cap(*half).fits(Size("ok", 12))


def test_whole_cores():
    c = cap(P.replace("CPUAlloc=2 ", "CPUAlloc=26 "))
    assert c.take(Size("look", 1)) and not c.take(Size("look", 1))


def test_placement_follows_the_size():
    c = cap(A, P)
    assert c.pick(C2).name == "a9550"                       # lower Weight first
    assert c.pick(Size("look", 1, 2048, extra=("--prefer=slow",))).name == "p5810"
    assert c.pick(Size("x", 2, 6144, extra=("-w", "p5810"))).name == "p5810"
    assert c.pick(Size("x", 2, 6144, extra=("--exclude=a9550",))).name == "p5810"
    assert c.pick(C8).name == "p5810"
    assert c.pick(FAST8) is None and [n.name for n in c.could(FAST8)] == ["a9550"]
    assert c.pick(Size("x", 1, extra=("--exclusive",))) is None
    assert c.could(Size("x", 1, partition="other")) == []


def test_option_and_feature_parsing():
    assert placing(["-wp5810", "-C", "fast", "--exclusive", "--gres=gpu:1"]) == {
        "nodelist": "p5810", "constraint": "fast", "exclusive": True}
    assert has_features("a&b", ("a", "b")) and not has_features("a&b", ("a",))
    assert has_features("a|b", ("b",)) and not has_features("a|b", ("c",))
    assert has_features("[rack1*2&rack2]", ())              # not read: SLURM decides


def gate(items, *lines, **kw):
    c = ctx("ab", **kw)
    c.capacity = cap(*lines)
    return plan(items, c)


def test_plan_fills_the_nodes_under_the_ceiling():
    items = [item("a", n, size=C2, waited_min=60 - n) for n in range(20)]
    start, why = gate(items, A, P)
    assert len(start) == 10
    r = why[items[-1].key]
    assert r.code == "room" and "no node has room for a c2 job" in r.text and "p5810" in r.text
    assert len(gate(items, A, P, jobs=8)[0]) == 8


def test_too_big_and_out_of_service():
    huge, fast = item("a", 0, size=Size("huge", 64)), item("a", 1, size=FAST8, waited_min=60)
    small = item("b", 0, size=C2)
    down = A.replace("State=MIXED", "State=MIXED+DRAIN")
    start, why = gate([huge, fast, small], down, P)
    assert why[huge.key].code == "too_big"
    assert why[fast.key].code == "node" and "out of service" in why[fast.key].text
    assert [i.key for i in start] == [small.key]            # a drained node holds up nobody else


def test_waiting_for_a_node_blocks_only_that_node():
    fast, small = item("a", 0, size=FAST8, waited_min=60), item("b", 0, size=C2)
    # the small job would land on a9550, which the big one waits for
    _, why = gate([fast, small], A, P)
    assert why[small.key].code == "backfill"
    # a9550 has no room for it either: it would go to p5810, so it may start
    start, why = gate([fast, small], A.replace("AllocMem=36864", "AllocMem=45056"), P)
    assert [i.key for i in start] == [small.key] and why[fast.key].code == "room"


def test_background_leaves_room_for_the_spare():
    one = A.replace("AllocMem=36864", "AllocMem=38912")     # 6G: one c2
    bg = item("a", 0, "background", size=C2)
    _, why = gate([bg], one, spare=C2)
    assert why[bg.key].code == "spare"
    assert len(gate([bg], A, P, spare=C2)[0]) == 1


def test_settle_counts_what_the_reading_missed():
    def rec(i, state, submitted):
        return jobs.JobRecord(id=str(i), backend="slurm", kind="step", project="a", wpid=str(i),
                              path="/p", by="t", size="c2", cpus=2, mem_mb=6144, state=state,
                              submitted=submitted)
    t = "2026-12-22T18:00:00Z"
    recs = [rec(1, "RUNNING", "2026-12-22T17:00:00Z"), rec(2, "PENDING", "2026-12-22T17:59:00Z"),
            rec(3, "RUNNING", "2026-12-22T18:00:05Z")]
    of = capacity.record_size({"sizes": {}})
    assert cap(P).settle(recs, of).nodes[0].free_cpus == 24
    assert cap(P).settle(recs, of, since=t).nodes[0].free_cpus == 22


# --- against the fake SLURM --------------------------------------------------------

def nodes(*ns):
    d = os.environ["WPK_FAKEBATCH_DIR"]
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "nodes.json"), "w") as fp:
        json.dump(list(ns), fp)


def auto(h, ceiling, **sched):
    config(h, jobs="auto", sizes={"look": {"cpus": 2, "mem": "4G"}}, **sched)
    p = os.path.join(h, "config.toml")
    text = open(p).read()
    with open(p, "w") as fp:
        fp.write("max_concurrent = %d\n" % ceiling + text)


def test_dispatch_and_view(home):  # noqa: F811
    auto(home, 8)
    nodes({"name": "fake1", "cpus": 4, "mem": 65536})
    rules({"match": "*", "pend_s": 999})
    for n in ("aaa", "bbb", "ccc"):
        new(n)
    d = Dispatcher()
    _, subs = d.pass_once()
    assert len(subs) == 2
    assert d.pass_once()[1] == []                           # pending jobs keep their room
    n = len(calls("scontrol"))
    snap = explain.snapshot(home)
    assert len(calls("scontrol")) == n == 2                 # the view asks SLURM nothing
    waiting = [r for r in d.last_plan[1].values() if r.code == "room"]
    assert len(waiting) == 1 and "no node has room" in waiting[0].text
    assert snap["nodes"] == ["fake1 0 CPUs, 56G"]
    assert "no node has room" in "\n".join(explain.lines(snap))


def test_ceiling_holds(home):  # noqa: F811
    auto(home, 1)
    rules({"match": "*", "pend_s": 999})
    new("aaa")
    new("bbb")
    assert len(Dispatcher().pass_once()[1]) == 1


def test_no_reading_falls_back_to_the_ceiling(home):  # noqa: F811
    auto(home, 2)
    nodes({"name": "fake1", "cpus": 1, "mem": 1024})
    open(os.path.join(os.environ["WPK_FAKEBATCH_DIR"], "nodes_fail"), "w").close()
    rules({"match": "*", "pend_s": 999})
    for n in ("aaa", "bbb", "ccc"):
        new(n)
    assert len(Dispatcher().pass_once()[1]) == 2


def test_nothing_due_reads_nothing(home):  # noqa: F811
    auto(home, 2)
    d = Dispatcher()
    d.pass_once()
    p = os.path.join(os.environ["WPK_FAKEBATCH_DIR"], "calls.log")
    assert not os.path.exists(p) or calls("scontrol") == []


def test_old_reading_is_ignored(home):  # noqa: F811
    from datetime import timedelta
    now = clock.now()
    capacity.save([parse_node(P)], now, home)
    assert capacity.load(now, home)[0] == [parse_node(P)]
    assert capacity.load(now + timedelta(minutes=11), home) == (None, None)


def test_schema():
    assert schema.validate_sched({"jobs": "auto"}) == []
    assert schema.validate_sched({"jobs": "lots"}) and schema.validate_sched({"cores": "auto"})
