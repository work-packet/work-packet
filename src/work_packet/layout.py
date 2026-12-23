"""Where a project keeps its runs (docs/run-binding-v1.md, stage A).

Two layouts share one engine:

- legacy (v0.2): the project directory holds ``project.toml`` and
  ``packets/<wpid>/``, and the card sits beside them;
- packet: the packet folder (usually a clone) holds the card
  ``<name>.wp.md`` and ``.wpk/``, which is the project directory:
  ``project.toml``, ``runs/<wpid>/``, ``state/``, ``identity/``, ``.setup/``.

The project directory's own name tells them apart, so nothing needs reading.
"""

import os

DOT = ".wpk"
OLD_DOT = ".work-packet"        # the name before 2026-12 (docs/wpk-rename-plan.md):
DOTS = (DOT, OLD_DOT)           # recognised until wpkd has moved the project
LEGACY_RUNS = "packets"
RUNS = "runs"
SUBS = "subs"                   # packets kept inside this one (docs/sub-packets.md §10)


def is_packet_layout(proj):
    return os.path.basename(os.path.normpath(proj)) in DOTS


def runs_dir(proj):
    """The folder holding the project's run directories."""
    return os.path.join(proj, RUNS if is_packet_layout(proj) else LEGACY_RUNS)


def subs_dir(proj):
    """The folder holding the packets this project's requests made."""
    return os.path.join(proj, SUBS)


def is_inside(proj):
    """Whether the project is kept inside another packet's."""
    up = os.path.dirname(os.path.normpath(proj))
    return os.path.basename(up) == SUBS and \
        os.path.isfile(os.path.join(os.path.dirname(up), "project.toml"))


def run_dir(proj, wpid):
    return os.path.join(runs_dir(proj), wpid)


def packet_folder(proj):
    """The folder the user sees: the packet folder for the packet layout, the
    project directory itself for a legacy project."""
    proj = os.path.normpath(proj)
    return os.path.dirname(proj) if is_packet_layout(proj) else proj


def card_path(proj, name):
    return os.path.join(packet_folder(proj), name + ".wp.md")


def project_of_runs(pdir):
    """The project directory owning runs folder ``pdir``, or None if ``pdir``
    is not one."""
    pdir = os.path.normpath(pdir)
    proj = os.path.dirname(pdir)
    b = os.path.basename(pdir)
    if b == LEGACY_RUNS and not is_packet_layout(proj):
        return proj
    if b == RUNS and is_packet_layout(proj):
        return proj
    return None
