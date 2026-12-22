"""Room on the batch system's nodes, for ``[sched] jobs = "auto"``
(docs/scheduler.md §5.6).

A backend's ``nodes()`` reads what each node has free and its ``placement()``
says where a size may go. ``Capacity`` answers whether one more job fits: per
node, since the free totals can look enough when no single node has the room.
The dispatcher takes a reading for each fill that has something due and saves it in
``sched/capacity.json``; the queue view explains itself from that file and
never asks the batch system.
"""

import copy
import json
import os
from dataclasses import asdict, dataclass

from .. import fsutil, schema
from .config import fmt_mem, sched_dir

FRESH_S = 600                   # the queue view ignores a saved reading older than this


@dataclass
class Node:
    name: str
    cpus: int                        # what jobs may use
    mem_mb: int
    free_cpus: int
    free_mem_mb: int
    up: bool = True                  # may start jobs now
    state: str = ""
    weight: int = 1                  # the batch system fills lower weights first
    threads: int = 1                 # CPUs per core: jobs get whole cores
    features: tuple = ()
    partitions: tuple = ()

    def describe(self):
        if not self.up:
            return "%s %s" % (self.name, self.state.lower() or "down")
        return "%s %d CPUs, %s" % (self.name, max(0, self.free_cpus),
                                   fmt_mem(max(0, self.free_mem_mb)))


class Capacity:
    """``placement(nodes, size)``: ``[(node, cpus, mem_mb)]``, the nodes ``size``
    may run on, likeliest first, and what it would take there."""

    def __init__(self, nodes, placement):
        self.nodes = nodes
        self.placement = placement

    def copy(self):
        return Capacity([copy.copy(n) for n in self.nodes], self.placement)

    def _where(self, size):
        for n, cpus, mem in self.placement(self.nodes, size):
            if n.up and n.free_cpus >= cpus and n.free_mem_mb >= mem:
                return n, cpus, mem
        return None

    def pick(self, size):
        """The node a ``size`` job would probably start on now, or None."""
        got = self._where(size)
        return got[0] if got else None

    def take(self, size):
        """Count one ``size`` job in; False (nothing counted) if none has room."""
        got = self._where(size)
        if got is None:
            return False
        n, cpus, mem = got
        n.free_cpus -= cpus
        n.free_mem_mb -= mem
        return True

    def fits(self, *sizes):
        """Would these all fit at once?"""
        trial = self.copy()
        return all(trial.take(s) for s in sizes)

    def could(self, size):
        """The nodes big enough for ``size`` when empty, up or not."""
        return [n for n, cpus, mem in self.placement(self.nodes, size)
                if n.cpus >= cpus and n.mem_mb >= mem]

    def settle(self, recs, size_of, since=None):
        """Count in our jobs the reading cannot hold: those still pending, and
        those submitted after it (``since``, a timestamp)."""
        for r in recs:
            if r.state == "PENDING" or (since and r.submitted and r.submitted > since):
                z = size_of(r)
                if z is not None:
                    self.take(z)
        return self


def path(h=None):
    return os.path.join(sched_dir(h), "capacity.json")


def save(nodes, now, h=None):
    os.makedirs(sched_dir(h), exist_ok=True)
    fsutil.atomic_write(path(h), json.dumps(
        {"t": schema.format_timestamp(now), "nodes": [asdict(n) for n in nodes]}) + "\n")


def load(now, h=None):
    """(nodes, timestamp) of the saved reading, or (None, None): none, or too old."""
    try:
        with open(path(h)) as fp:
            d = json.load(fp)
        if abs((now - schema.parse_timestamp(d["t"])).total_seconds()) > FRESH_S:
            return None, None
        return [Node(**dict(n, features=tuple(n["features"]), partitions=tuple(n["partitions"])))
                for n in d["nodes"]], d["t"]
    except (OSError, ValueError, KeyError, TypeError):
        return None, None


def record_size(cfg):
    """A function giving a job record's Size: the config's, with the shape the
    job was submitted with (the config may have changed since)."""
    import dataclasses
    from .config import Size, size

    def of(r):
        z = size(cfg, r.size) or Size(r.size or "?", r.cpus)
        return dataclasses.replace(z, cpus=r.cpus, mem_mb=r.mem_mb)
    return of
