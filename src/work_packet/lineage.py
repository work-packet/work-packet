"""Sub-packets: which packet handed work to which (docs/sub-packets.md §2).

A sub-packet is a whole packet with a parent: ``[origin] parent`` in its
``project.toml`` is the WPID of the parent project's root packet. That is not
``status.md``'s ``parent``, a child inside one project (``spawn.py``).

Packets from before ``parent`` say only ``[origin] by = "packet:<wpid>"``, which
counts as the parent unless ``link = "sibling"``.

``sender`` says whose words a note carries: only the owner's override a step's
instruction (``notes.py``).
"""

import os

from . import layout, registry, schema

SIBLING = "sibling"


class LineageError(ValueError):
    pass


def here(env=None):
    """``(entry, wpid)`` of the packet this command runs for, or None: ``$WPK_WPID``,
    else, for an agent, the packet whose folder it is in. An editor or a terminal
    wpk did not open sets no ``$WPK_WPID``. A person in a packet's folder is
    just a person in a folder."""
    from . import guard, presence
    env = os.environ if env is None else env
    wpid = env.get("WPK_WPID")
    if wpid:
        hits = registry.find_packets(wpid)
        return (hits[0][0], os.path.basename(hits[0][1])) if len(hits) == 1 else None
    if not guard.is_agent(env):
        return None
    try:
        proj = presence.find_project(os.getcwd())
    except OSError:
        return None
    if proj is None:
        return None
    proj = os.path.realpath(proj)
    e = next((x for x in registry.entries() if os.path.realpath(x["path"]) == proj), None)
    return (e, e["root"]) if e else None


def origin(entry):
    from .tomlio import load_toml
    try:
        o = load_toml(os.path.join(entry["path"], "project.toml")).get("origin")
    except (OSError, ValueError):
        return {}
    return o if isinstance(o, dict) else {}


def parent_wpid(o):
    """The parent's WPID from an ``[origin]`` table, or None."""
    if o.get("parent"):
        return str(o["parent"])
    by = o.get("by")
    if o.get("link") != SIBLING and isinstance(by, str) and by.startswith("packet:"):
        return by.split(":", 1)[1]
    return None


def is_sub(entry, wpids):
    return parent_wpid(origin(entry)) in set(wpids)


def subs(entry, h=None):
    """The registered projects whose parent is ``entry``'s, by name."""
    try:
        want = set(os.listdir(layout.runs_dir(entry["path"]))) | {entry["root"]}
    except OSError:
        want = {entry["root"]}
    return sorted((e for e in registry.entries(h) if e["name"] != entry["name"]
                   and is_sub(e, want)), key=lambda e: e["name"])


def inside(entry, h=None, deep=False):
    """The packets kept in ``entry``'s own folder (docs/sub-packets.md §10), by name;
    ``deep``: and those kept in them."""
    es = registry.entries(h)
    out, todo = [], [entry["root"]]
    while todo:
        w = todo.pop(0)
        got = sorted((e for e in es if e.get("within") == w and e not in out),
                     key=lambda e: e["name"])
        out += got
        if deep:
            todo += [e["root"] for e in got]
    return out


def parent(entry, h=None):
    """The entry of ``entry``'s parent project; None without one (or if it is gone)."""
    w = parent_wpid(origin(entry))
    if not w:
        return None
    for e in registry.entries(h):
        if e["root"] == w or os.path.isdir(layout.run_dir(e["path"], w)):
            return e
    return None


def ancestors(entry, h=None):
    """Parent, grandparent, ...; stops at a loop."""
    out, names = [], {entry["name"]}
    p = parent(entry, h)
    while p is not None and p["name"] not in names:
        out.append(p)
        names.add(p["name"])
        p = parent(p, h)
    return out


def _height(entry, h=None, seen=()):
    kids = [k for k in subs(entry, h) if k["name"] not in seen]
    return 1 + max(_height(k, h, tuple(seen) + (entry["name"],)) for k in kids) if kids else 0


def limits(h=None):
    try:
        ds = registry.load_config_file(h).get("dispatch") or {}
    except registry.ConfigError:
        ds = {}
    return dict(schema.DISPATCH_DEFAULTS, **ds)


def unfinished(entry):
    """Whether the project's root packet still has work to do."""
    from .packet import Packet
    from . import frontmatter, views
    try:
        m, _ = Packet(layout.run_dir(entry["path"], entry["root"])).load_status()
    except (OSError, frontmatter.FrontMatterError):
        return False
    return m.get("state") != "COMPLETED" and views.lifecycle(m) == "open"


def refusal(p, n=1, height=0, h=None):
    """Why ``p`` may not get ``n`` more sub-packets (``height``: levels already
    under them), or None."""
    lim = limits(h)
    depth = len(ancestors(p, h)) + 1 + height
    if depth > lim["max_depth"]:
        return ("sub-packets of %s would be %d levels deep; [dispatch] max_depth is %d "
                "(--sibling makes packets without a parent)" % (p["name"], depth,
                                                                 lim["max_depth"]))
    live = sum(1 for k in subs(p, h) if unfinished(k))
    if live + n > lim["max_open"]:
        return ("%s would have %d unfinished sub-packets; [dispatch] max_open is %d" % (
            p["name"], live + n, lim["max_open"]))
    return None


def set_parent(entry, p, by, h=None):
    """Make ``entry`` a sub-packet of ``p`` (None: of nothing). Returns what changed."""
    from . import project
    if p is not None:
        if p["name"] == entry["name"] or entry["name"] in [a["name"] for a in ancestors(p, h)]:
            raise LineageError("%s is %s: that would make a loop" % (
                p["name"], "itself" if p["name"] == entry["name"] else
                "a sub-packet of %s" % entry["name"]))
        cur = parent(entry, h)
        if cur is None or cur["name"] != p["name"]:
            why = refusal(p, 1 if unfinished(entry) else 0, _height(entry, h), h)
            if why:
                raise LineageError(why)

    def change(d):
        o = d.setdefault("origin", {})
        old = dict(o)
        o.pop("parent", None)
        o.pop("link", None)
        if p is not None:
            o["parent"] = p["root"]
        elif parent_wpid(o):
            o["link"] = SIBLING
        if o == old:
            return []
        return ["parent = %s" % (p["name"] if p is not None else "none")]
    got = project.change_settings(entry["path"], change, by)
    if got and p is not None:           # a stop from before it had this parent is not news
        from . import checkin
        checkin.baseline(entry, h)
    return got


def sender(pkt, owner=False, env=None):
    """``(kind, name)`` for a note to ``pkt`` sent by this process: ``owner`` (a person,
    or their session in this same packet), ``parent`` or ``peer`` (an agent working
    for another packet). ``owner``: a session passing on the person's own words;
    refused for a runner step, which has no person in it."""
    from . import guard
    from .livecard import _entry_of
    env = os.environ if env is None else env
    step = bool(env.get("WPK_STEP"))
    if owner and step:
        raise LineageError("a runner step cannot speak for the owner; leave out --owner")
    if owner or not guard.is_agent(env):
        return "owner", None
    me = here(env)
    if me is None:
        return ("peer", None) if step else ("owner", None)
    e = _entry_of(pkt.path)
    if e is None:
        return "peer", me[0]["name"]
    if e["name"] == me[0]["name"]:
        if not step:
            return "owner", None
        up = pkt.load_status()[0].get("parent")
        return ("parent" if up == me[1] else "peer"), me[0]["name"]
    up = parent(e)
    return ("parent" if up is not None and up["name"] == me[0]["name"] else "peer"), \
        me[0]["name"]
