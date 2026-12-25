"""``wpk tick``: one scheduler pass over every registered project (stage1-plan §5)."""

import logging
import os
from dataclasses import dataclass, field
from typing import List, Optional

from . import clock, frontmatter, layout, lease, schema, waiting
from .packet import Packet

log = logging.getLogger(__name__)


@dataclass(order=True)
class Due:
    due: str                      # the timestamp it became due: sort key
    project: str
    wpid: str
    path: str = field(compare=False)
    state: str = field(compare=False)
    next_size: Optional[str] = field(default=None, compare=False)   # status.md (§5.2)
    next_mem: Optional[int] = field(default=None, compare=False)    # MB, status.md


@dataclass
class Ran:
    due: Due
    code: int
    msg: str


@dataclass
class TickResult:
    ran: List[Ran] = field(default_factory=list)
    passes: int = 0

    def count(self, code):
        return sum(1 for r in self.ran if r.code == code)


def due(entries, now=None):
    """Packets that may step now, oldest-due first. Leased ones are left out."""
    now = now or clock.now()
    out = []
    for e in entries:
        pdir = layout.runs_dir(e["path"])
        try:
            names = sorted(os.listdir(pdir))
        except OSError:
            continue
        for w in names:
            if not schema.is_wpid(w):
                continue
            pkt = Packet(os.path.join(pdir, w))
            try:
                meta, _ = pkt.load_status()
            except (OSError, frontmatter.FrontMatterError):
                continue
            st = meta.get("state")
            if st == "RUNNABLE":
                when = meta.get("updated") or ""
            elif st == "SLEEPING" and meta.get("wake_at"):
                try:
                    late = schema.parse_timestamp(meta["wake_at"]) > now
                except ValueError:
                    continue
                if late and not waiting.wake_due(pkt, meta):
                    continue        # what it waits on wakes it early (waiting-v1 §4)
                when = meta["updated"] if late else meta["wake_at"]
            else:
                continue
            held = lease.read(pkt.lease_path)
            if held is not None and not lease.is_stale(held, now):
                continue
            out.append(Due(when, e["name"], w, pkt.path, st, meta.get("next_size"),
                           meta.get("next_mem_mb")))
    return sorted(out)


def next_wake(entries, after=None):
    """The earliest ``wake_at`` of a ``SLEEPING`` packet or due time of a schedule, or
    None. With ``after``, only those later than it."""
    from . import schedules
    best = None
    for e in entries:
        t = schedules.next_due(e["path"])
        if t is not None and (after is None or t > after) and (best is None or t < best):
            best = t
        pdir = layout.runs_dir(e["path"])
        try:
            names = os.listdir(pdir)
        except OSError:
            continue
        for w in names:
            if not schema.is_wpid(w):
                continue
            try:
                meta, _ = Packet(os.path.join(pdir, w)).load_status()
                if meta.get("state") != "SLEEPING" or not meta.get("wake_at"):
                    continue
                t = schema.parse_timestamp(meta["wake_at"])
            except (OSError, frontmatter.FrontMatterError, ValueError):
                continue
            if after is not None and t <= after:
                continue
            best = t if best is None or t < best else best
    return best


def tick(entries, jobs=1, until_idle=False, max_steps=None, report=lambda r: None,
         stop=lambda: False, home=None):
    """One pass, or with ``until_idle`` passes until nothing is due or nothing moved.

    A pass starts each packet due at its start at most once, through the
    dispatcher with the local backend (docs/scheduler-plan.md Q1.17), so the
    pool's mode, holds, classes and sizes apply; ``jobs`` steps at once.
    ``stop`` is checked before each step starts (the runner's shutdown).
    """
    from .sched.backends.local import Local
    from .sched.dispatcher import Dispatcher
    d = Dispatcher(home=home, backend=Local(home), jobs=jobs, report=report,
                   entries=lambda: entries)
    res = TickResult()
    _sync_requests(home)
    while not stop():
        budget = None if max_steps is None else max_steps - len(res.ran)
        if budget is not None and budget <= 0:
            break
        d.commands()                    # a schedule's command starts with no step due
        items, _ = d.context()
        if not items:
            break
        ran = d.tick_pass({it.key for it in items}, budget, stop)
        res.passes += 1
        res.ran += ran
        # Stop when nothing committed or failed: what is left is leased or not runnable.
        _sync_requests(home)
        if not until_idle or not any(r.code in (0, 1) for r in ran):
            break
    return res


def _sync_requests(home, background=False):
    """Bring back the results of finished requests (docs/delegation.md §5), send those an
    approved plan queued (``background``: in a thread, since a new project may clone), run
    the schedules that are due (``schedules.sync``), then
    tell parents about their sub-packets (``checkin.sync``). Never raises:
    a request that can't be delivered now is tried again on the next pass."""
    from . import checkin, requests, schedules, transitions, upward
    try:
        for name, msg in schedules.sync(home):
            log.info("%s: %s", name, msg)
    except Exception:                  # noqa: BLE001
        log.exception("schedules")
    try:
        for name, msg in upward.run(home):
            log.info("parents: %s %s", name, msg)
    except Exception:                  # noqa: BLE001
        log.exception("carrying out what parents decided")
    try:
        requests.start_queued(home, background)
        moved = requests.sync(home)
    except Exception:                  # noqa: BLE001 - keep the scheduler going
        log.exception("request sync failed")
        moved = []
    for e, msg in moved:
        log.info("request %s of %s: %s", e["id"], e["from"]["wpid"][:8], msg)
    try:
        for name, msg in transitions.sync(home):
            log.info("state change: %s %s", name, msg)
    except Exception:                  # noqa: BLE001
        log.exception("telling parents of state changes")
    try:
        for name, msg in checkin.sync(home):
            log.info("check-in: %s %s", name, msg)
    except Exception:                  # noqa: BLE001
        log.exception("check-in sync failed")
