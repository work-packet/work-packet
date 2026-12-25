"""The ``wpk`` command line. Stage 1 subcommands land here (docs/stage1-plan.md)."""
import argparse
import os
import re
import sys

from .__about__ import __version__


def cmd_check(args) -> int:
    from .check import check
    rep = check(args.path)
    base = os.path.abspath(args.path) if args.path else None
    for i in rep.issues:
        if args.quiet and i.level != "error":
            continue
        p = i.path
        if base and (p == base or p.startswith(base + os.sep)):
            p = os.path.relpath(p, base)
        loc = p if i.field is None else "%s: %s" % (p, i.field)
        print("%s: %s: %s" % (i.level, loc, i.msg))
    ne, nw = len(rep.errors), len(rep.warnings)
    print("%d error%s, %d warning%s" % (ne, "" if ne == 1 else "s",
                                         nw, "" if nw == 1 else "s"),
          file=sys.stderr)
    if ne or (args.strict and nw):
        return 1
    return 0


def _outcome(out) -> int:
    print("wpk: %s" % out.msg, file=sys.stderr)
    return out.code


def _poke():
    """wpkd looks for due packets now, not at its next poll (agent-dispatch.md P0.2)."""
    from .sched import home_lease
    return home_lease.poke()


class Terminated(BaseException):
    """SIGTERM: the scheduler cancelled this step (Stop now, a farm limit)."""


def _on_term(signum, frame):
    import signal
    signal.signal(signal.SIGTERM, signal.SIG_IGN)   # once: let the unwinding finish
    raise Terminated()


def cmd_step(args) -> int:
    import signal
    from . import executor
    signal.signal(signal.SIGTERM, _on_term)     # unwind: kill the model, free the lease
    try:
        return _outcome(executor.step(args.target, force=args.force, lost=args.lost))
    except Terminated:
        print("wpk: step stopped (SIGTERM)", file=sys.stderr)
        return 128 + signal.SIGTERM


def cmd_recover(args) -> int:
    from . import executor
    return _outcome(executor.recover(args.target))


def _err(msg, code=4) -> int:
    print("wpk: %s" % msg, file=sys.stderr)
    return code


def _packet(target):
    """A packet from a target: a WPID, project name or directory. None or ``.``:
    ``$WPK_WPID``, else the packet whose folder you are in (a Claude session's
    skill runs where it works)."""
    from . import registry
    from .packet import Packet
    if not target or target == ".":
        if os.environ.get("WPK_WPID"):
            target = os.environ["WPK_WPID"]
        else:
            from . import layout, presence
            from .tomlio import load_toml
            proj = presence.find_project(os.getcwd())
            if proj is None:
                raise registry.LookupFailed("which packet? Name it, or run this in a "
                                            "packet's folder")
            try:
                root = load_toml(os.path.join(proj, "project.toml"))["root"]
            except (OSError, ValueError, KeyError) as e:
                raise registry.LookupFailed("%s: %s" % (proj, e)) from None
            return Packet(layout.run_dir(proj, root))
    return Packet(registry.resolve(target))


def cmd_new(args) -> int:
    from . import project
    if args.prompt_file:
        try:
            with open(args.prompt_file, encoding="utf-8") as fp:
                prompt = fp.read()
        except OSError as e:
            return _err(str(e))
    else:
        prompt = args.prompt
    copy = None
    if args.from_setup:
        from . import setup
        try:
            src = _project_dir(args.from_setup)
            copy = setup.copy_setup(project.load_project(src), args.name, src)
        except (ValueError, project.ProjectError) as e:
            return _err(str(e))
    packet = args.here or args.packet
    if args.here and args.dir:
        return _err("--here and --dir: give one")
    try:
        plan = project.new(args.name, prompt, path=os.getcwd() if args.here else args.dir,
                           model=args.model, tz=args.tz, paused=args.paused,
                           dry_run=args.dry_run, extra=copy, packet=packet)
    except (project.ProjectError, OSError) as e:
        return _err(str(e))
    verb = "Would create" if args.dry_run else "Created"
    print("%s project %s at %s" % (verb, plan.name, plan.path))
    for f in plan.files:
        print("  " + f)
    print("Root packet %s, model %s, zone %s" % (plan.root, plan.model, plan.tz or "local"))
    print("Steps run with --permission-mode %s --allowedTools %s" % (
        plan.permission_mode, ",".join(plan.allowed_tools)))
    if args.dry_run:
        return 0
    if packet:
        from . import layout
        folder = layout.packet_folder(plan.path)
        print("Steps work in %s (the packet folder); the card is %s." % (
            folder, os.path.basename(layout.card_path(plan.path, plan.name))))
    if prompt is None:
        print("The root is held for setup. Fill in %s:" % plan.path)
        print("  prompt.md   the first instruction (or `wpk instruct %s --template outline`)"
              % plan.name)
        if not packet:
            print("  work/       what the task works on: git clones (steps get a worktree "
                  "of each), or any directory")
        print("  state/      plans and notes the steps read (copied in at the first step)")
        print("  identity/   links to read-only material")
        print("Next: `wpk setup %s` (a guided setup), or `wpk doctor %s` (what is missing)."
              % (plan.name, plan.name))
    else:
        print("Run `wpk tick` to start it%s." % (" (it is PAUSED: `wpk resume %s` first)"
                                                 % plan.name if args.paused else ""))
    return 0


def cmd_start(args) -> int:
    """docs/starters-v1.md: make a packet with a starter, or from a recipe; many
    at once with --recipes (docs/agent-dispatch.md §5.1)."""
    import json
    from . import starters, templates
    if args.list or not (args.starter or args.recipe or args.recipes):
        for n in starters.names():
            s = starters.get(n)
            print("%-8s %s" % (n, s.help))
            for f in s.fields:
                print("         %-8s %s%s%s" % (f.key + "=", f.label, " (%s)" % f.placeholder
                                                    if f.placeholder else "",
                                                    ", required" if f.required else ""))
        print("every starter: name= dir= board= objective= inputs=F,G copy=F,G "
              "deliver=push|draft-pr|pr gate=CMD from= model= harness= hold=no")
        for n, e in starters.broken().items():
            print("%s: did not load: %s" % (n, e))
        board = _here_board() or None
        ts = templates.templates(board or "main")
        if ts:
            print("\nTemplates (wpk start <template> key=value; `wpk template show <name>`):")
            for t in ts:
                print("  " + _template_line(t))
        return 0
    if args.go and args.open:
        return _err("--go hands it to the runner, --open to you: give one")
    say = (lambda ln: print(ln, file=sys.stderr)) if args.json else print
    try:
        if args.recipes:
            fp = sys.stdin if args.recipes == "-" else open(args.recipes, encoding="utf-8")
            with fp:
                items = json.load(fp)
            if not isinstance(items, list) or not items:
                return _err("--recipes: a JSON list of recipes")
            recipes = [_batch_item(x, say) for x in items]
        elif args.recipe:
            fp = sys.stdin if args.recipe == "-" else open(args.recipe, encoding="utf-8")
            with fp:
                recipes = [starters.check(json.load(fp))]
        else:
            vals = {}
            for kv in args.values:
                k, eq, v = kv.partition("=")
                if not eq:
                    return _err("%s: give key=value" % kv)
                vals[k] = v
            if args.search:
                for c in starters.get(args.starter).search(args.search, vals.get(
                        args.search, ""), vals):
                    print("%-40s %s" % (c["value"], c["label"]))
                return 0
            if args.starter not in starters.names() and _template_of(args.starter, vals):
                recipes = [_from_template(args.starter, vals, say)]
            else:
                recipes = [starters.from_values(args.starter, vals)]
    except (starters.StartError, templates.RenderError, ValueError, OSError) as e:
        return _err(str(e))
    refused = _dispatch_guard(recipes)
    if refused:
        return _err(refused)
    try:
        _lineage(recipes, batch=len(recipes) > 1 or bool(args.recipes),
                 parent=args.parent, sibling=args.sibling)
    except ValueError as e:
        return _err(str(e))
    for r in recipes:
        if args.go:
            r["hold"] = False
        if args.open:
            r["hold"] = True
    # Every recipe is checked before any is made: one refusal refuses them all.
    previews, problems = [], []
    for r in recipes:
        try:
            previews.append(starters.preview(r))
        except starters.StartError as e:
            previews.append(None)
            problems.append("%s: %s" % (r.get("name"), e))
    folders = [starters.folder_of(r) for r in recipes]
    for f in sorted(set(f for f in folders if folders.count(f) > 1)):
        problems.append("%s: more than one recipe makes it" % f)
    names = [r["name"] for r in recipes]
    for n in sorted(set(n for n in names if names.count(n) > 1)):
        problems.append("%s: more than one recipe is named it" % n)
    if args.json and args.dry_run:
        print(json.dumps([{"recipe": r, "preview": pv} for r, pv in zip(recipes, previews)]
                         if len(recipes) > 1 or args.recipes else
                         dict(recipe=recipes[0], preview=previews[0]), indent=2, sort_keys=True))
    else:
        for r, pv in zip(recipes, previews):
            for ln in pv or ():
                say(ln)
            if len(recipes) > 1:
                say("")
    if problems:
        for p in problems:
            print("wpk: refused: %s" % p, file=sys.stderr)
        return _err("nothing was made" if len(recipes) > 1 else problems[0].split(": ", 1)[1])
    if args.dry_run:
        return 0
    made = []
    for r in recipes:
        try:
            plan = starters.make(r, progress=_new_progress(sys.stderr),
                                 keep_failed=getattr(args, "keep_on_fail", False))
        except (starters.StartError, OSError) as e:
            if made:
                print("wpk: made %s before this failed" % ", ".join(m["name"] for m in made),
                      file=sys.stderr)
            return _err("%s: %s" % (r["name"], e))
        out = _made(plan, r, args.open)
        made.append(out)
        say("Created %s: the card is %s" % (plan.name, layout_card(plan)))
        bad = starters.setup_failure(plan)
        if bad:
            out["setup_failed"] = bad
            print("wpk: %s: dependencies failed; kept, held, to fix by hand in %s "
                  "(see %s): %s" % (plan.name, starters.folder_of(r), starters.FAILURE_INPUT,
                                    bad["error"]), file=sys.stderr)
        if out.get("open_url"):
            say("Open it: %s" % out["open_url"])
        elif out.get("open_note"):
            say(out["open_note"])
    _record_dispatch(made, recipes)
    if args.go:
        _poke()
    if args.json:
        print(json.dumps(made if len(recipes) > 1 or args.recipes else made[0], indent=2))
    return 0


def _template_of(name, vals):
    """The template ``name`` on the board it would go on, or None."""
    from . import registry, templates
    return templates.get(name, vals.get("board") or _here_board() or registry.DEFAULT_BOARD)


def _from_template(name, vals, say=print):
    """The recipe template ``name`` makes from ``vals`` (docs/prompt-intake.md §4.3)."""
    from . import registry, templates
    board = vals.get("board") or _here_board() or registry.DEFAULT_BOARD
    t = templates.get(name, board)
    if t is None:
        raise templates.RenderError("no template %r on board %s" % (name, board))
    if t.spec.get("setup"):
        say("note: template %s has setup commands; wpk does not run them yet "
            "(docs/prompt-intake.md T5)" % name)
    return templates.recipe(t, vals, board)


def _batch_item(x, say=print):
    """One item of --recipes: ``{"starter": ..., field values}``, ``{"template":
    ..., parameters}`` or a recipe."""
    from . import starters
    if not isinstance(x, dict):
        raise starters.StartError("--recipes: each item is a JSON object")
    if "template" in x:
        vals = {k: v for k, v in x.items() if k != "template"}
        return _from_template(x["template"], vals, say)
    if "starter" in x:
        vals = {k: v for k, v in x.items() if k != "starter"}
        for k in ("hold",):
            if k in vals and isinstance(vals[k], bool):
                vals[k] = "yes" if vals[k] else "no"
        return starters.from_values(x["starter"], vals)
    r = dict(x)
    if r.get("inputs"):
        r["inputs"] = starters.read_inputs(r["inputs"])
    return starters.check(r)


def _dispatch_guard(recipes):
    """Refusals for a session making packets (docs/agent-dispatch.md §5.5): too
    many at once; a runner step (unless ``[dispatch] steps``); a packet nested
    in this one's folder by default."""
    from . import registry, schema, starters
    try:
        ds = dict(schema.DISPATCH_DEFAULTS, **(registry.load_config_file().get("dispatch")
                                               or {}))
    except registry.ConfigError:
        ds = dict(schema.DISPATCH_DEFAULTS)
    if len(recipes) > ds["max_batch"]:
        return ("%d packets at once; [dispatch] max_batch is %d" % (len(recipes),
                                                                    ds["max_batch"]))
    if os.environ.get("WPK_STEP") and not ds["steps"] and not _step_may_dispatch():
        return ("a runner step does not make packets (`wpk set <project> dispatch=true` "
                "allows it for one project, [dispatch] steps = true for all); say what is "
                "needed in the report instead")
    if os.environ.get("WPK_WPID"):
        bad = [r["name"] for r in recipes if not starters.placed(r)]
        if bad:
            return ("%s: no dir= and no packet directory set; from inside a packet that "
                    "would nest it here. Set [packets] root (or the board's dir), or pass "
                    "dir=" % ", ".join(bad))
    return None


def _step_may_dispatch():
    """``[permissions] dispatch`` of the project whose step this is."""
    from . import project
    try:
        e = _entry_of(os.environ["WPK_WPID"])
        return bool(e and (project.load_project(e["path"]).get("permissions") or {})
                    .get("dispatch"))
    except Exception:                   # noqa: BLE001  not allowed when unsure
        return False


def _lineage(recipes, batch, parent=None, sibling=False):
    """``[origin] by`` (the packet whose session made it, or you, in a batch),
    ``batch`` (docs/agent-dispatch.md §5.2), and ``parent``: made from a packet, they
    are its sub-packets (docs/sub-packets.md §2) unless ``sibling``; ``parent`` names
    another. A packet you make alone gets none. Raises LineageError."""
    import secrets
    from . import clock, lineage
    me = lineage.here()
    by = "packet:%s" % me[1] if me else "user"
    up = None
    if parent:
        up = _entry_of(parent)
        if up is None:
            raise lineage.LineageError("--parent %s: no such packet" % parent)
    elif me and not sibling:
        up = me[0]
    if up is not None:
        why = lineage.refusal(up, len(recipes))
        if why:
            raise lineage.LineageError(why)
    if not batch and by == "user" and up is None:
        return
    bid = None
    if batch:
        bid = "b-%s-%s" % (clock.now().strftime("%Y%m%d-%H%M"), secrets.token_hex(2))
    for r in recipes:
        o = r.setdefault("origin", {})
        o.setdefault("by", by)
        if bid:
            o["batch"] = bid
        if up is not None:
            o["parent"] = up["root"]
        elif me:
            o["link"] = lineage.SIBLING


def _board_url(path):
    """``path`` on the board, as a link for outside it: ``[notify] link``, else the
    running board's first URL; None without either."""
    from . import registry
    try:
        base = (registry.load_config_file().get("notify") or {}).get("link") or ""
    except registry.ConfigError:
        base = ""
    if not base:
        try:
            from .dash.server import read_state
            st = read_state(registry.home()) or {}
        except ImportError:
            st = {}
        base = (st.get("urls") or [""])[0]
    return base.rstrip("/") + path if base else None


def _made(plan, r, open_how):
    """What --json says of a packet made; with ``open_how``, it is opened for you."""
    import urllib.parse
    from . import deliver, layout, registry
    e = registry.get(plan.name) or {"name": plan.name, "path": plan.path, "root": plan.root}
    out = {"name": plan.name, "wpid": plan.root, "folder": layout.packet_folder(plan.path),
           "branch": (r.get("clone") or {}).get("branch"), "board": r.get("board") or "main",
           "url": _board_url("/p/%s" % urllib.parse.quote(plan.name)),
           "state": "held" if r["hold"] or not r.get("objective") else "runnable"}
    b = deliver.badge(e)
    if b:
        out["deliver"] = b["text"]
    if open_how:
        out.update(_open_for_you(e, plan, r, open_how))
    return out


def _open_for_you(e, plan, r, how):
    """``--open``: the packet is yours (claimed), its objective waits as the
    kickoff for the first session, and a link opens it (docs/agent-dispatch.md §6)."""
    import shutil
    import subprocess
    from urllib.parse import quote
    from . import actions, ide, layout, registry, setup
    from .packet import Packet
    actions.claim(e)
    tg = setup.target(plan.path)
    pkt = Packet(layout.run_dir(plan.path, plan.root))
    if r.get("objective"):
        from . import fsutil
        fsutil.atomic_write(ide.kickoff_path(plan.path), ide.kickoff_text(
            r["objective"], [i["name"] for i in r.get("inputs") or ()], pkt.state_dir))
    ws = ide.kickoff_workspace(tg, pkt)
    try:
        cfg = ide.load_config()
    except Exception:                   # noqa: BLE001  the link is a nicety
        cfg = {}
    out = {"kickoff": os.path.exists(ide.kickoff_path(plan.path))}
    if how == "ide-web":
        if not cfg.get("web"):
            out["open_note"] = "web VS Code is off ([ide] web); open it from the board"
            return out
        from .dash import ide as dide
        try:
            key = dide.Backends(registry.home(), cfg).register(ws, None, plan.name, plan.root,
                                                               None)
        except Exception as ex:         # noqa: BLE001
            out["open_note"] = "could not register it with the board's VS Code: %s" % ex
            return out
        ide.allow_automatic_tasks()
        url = _board_url("/ide/%s/?workspace=%s" % (key, quote(ws, safe="/")))
        if url:
            out["open_url"] = url
        else:
            out["open_note"] = "the board is not running: open %s from it" % plan.name
        return out
    from .dash.tailscale import Tailnet
    try:
        host = ide.ssh_host(cfg, Tailnet())
    except Exception:                   # noqa: BLE001
        host = None
    out["open_url"] = "vscode://vscode-remote/ssh-remote+%s%s?windowId=_blank" % (
        host, quote(ws, safe="/")) if host else "vscode://file%s" % quote(ws, safe="/")
    if os.environ.get("VSCODE_IPC_HOOK_CLI") and shutil.which("code"):
        try:
            subprocess.Popen(["code", "--new-window", ws], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            out["opened"] = True
        except OSError:
            pass
    return out


def _record_dispatch(made, recipes):
    """The dispatching packet's journal: a ``dispatched`` record (§5.2)."""
    from . import clock, journal, lineage, registry, schema
    me = lineage.here()
    if me is None:
        return
    wpid = me[1]
    from .packet import Packet
    try:
        pkt = Packet(registry.resolve(wpid))
        journal.append(pkt.journal_path, {
            "type": "dispatched", "t": schema.format_timestamp(clock.now()),
            "by": "session", "made": [m["name"] for m in made],
            "batch": (recipes[0].get("origin") or {}).get("batch")})
    except Exception:                   # noqa: BLE001  lineage is also in each [origin]
        pass


def _new_progress(out):
    """``wpk new``'s progress on ``out``: each step, each package as IVPM
    finishes it, and (on a terminal) git's progress on one line."""
    tty = out.isatty()
    label, mark = {}, {"ok": "ok", "fail": "FAILED", "skip": "skipped"}
    shown = [False]

    def say(text):
        if shown[0]:
            out.write("\r\x1b[K")
            shown[0] = False
        out.write(text + "\n")
        out.flush()

    def on(ev):
        k = ev["k"]
        if k == "step":
            if ev["state"] == "run":
                label[ev["id"]] = ev["label"]
                say("%s ..." % ev["label"])
            else:
                say("%s: %s%s%s" % (label.get(ev["id"]) or ev.get("label") or ev["id"],
                                    mark.get(ev["state"], ev["state"]),
                                    " (%ss)" % ev["secs"] if ev.get("secs") is not None else "",
                                    ", " + ev["note"] if ev.get("note") else ""))
        elif k == "pkg" and ev["name"] != "[clone]" and ev["state"] != "run":
            say("  %s %s%s" % (ev["name"], mark[ev["state"]],
                               ": " + ev["error"] if ev.get("error") else ""))
        elif k == "task" and ev["state"] in ("ok", "fail") and not ev.get("pkg"):
            say("  [%s] %s" % (ev["name"], mark[ev["state"]]))
        elif k == "note":
            say("  " + ev["text"])
        elif k == "git" and tty:
            out.write("\r\x1b[K  %s%s %d%%" % (ev["pkg"] + ": " if ev.get("pkg") and
                                               ev["pkg"] != "[clone]" else "", ev["phase"],
                                               ev["pct"]))
            out.flush()
            shown[0] = True
    return on


def layout_card(plan):
    from . import layout
    return layout.card_path(plan.path, plan.name)


def cmd_convert(args) -> int:
    from . import convert
    try:
        p = convert.convert(args.name, dry_run=args.dry_run)
    except (convert.ConvertError, OSError) as e:
        return _err(str(e))
    verb = "Would move" if args.dry_run else "Moved"
    if p["in_place"]:
        print("%s %s into %s" % (verb, ", ".join(p["items"]), p["dot"]))
    else:
        print("%s %s to %s" % (verb, p["from"], p["dot"]))
    print("  packets/ -> runs/ (%d runs)" % len(p["runs"]))
    if p["card"]:
        print("  card -> %s" % p["new_card"])
    print("Packet folder: %s" % p["folder"])
    if args.dry_run:
        return 0
    print("Backup: %s" % p["backup"])
    if p["checks"]:
        for x in p["checks"]:
            print("  problem: %s" % x)
        return 1
    print("Checked: history verifies, stats agree, wpk check clean.")
    return 0


def cmd_adopt(args) -> int:
    from . import project
    try:
        e = project.adopt(args.dir)
    except (project.ProjectError, OSError) as ex:
        return _err(str(ex))
    print("Registered %s (%s)" % (e["name"], e["path"]))
    return 0


def cmd_rm(args) -> int:
    """wpk rm: off the board, history kept (``--forget``: the registry entry only)."""
    from . import closeout, registry
    e = registry.get(args.name)
    if e is None:
        return _err("no registered project named %r" % args.name)
    if args.forget:
        registry.unregister(args.name)
        print("Removed %s from the registry; its files are untouched" % args.name)
        return 0
    try:
        rec = closeout.close(e, keep_lifecycle=True)
    except closeout.CloseError as ex:
        return _err(str(ex))
    print("Removed %s from the board (closed as %s); its files are untouched"
          % (args.name, rec["id"]))
    return 0


def cmd_close(args) -> int:
    """wpk close: off the board, and with --delete its folder too
    (docs/close-remove-plan.md)."""
    from . import closeout
    e = _entry_of(args.target or os.environ.get("WPK_WPID") or ".")
    if e is None:
        return _err("no registered project for %r" % (args.target or "."))
    try:
        rec = closeout.close(e, stop=args.stop, drop=args.drop, delete=args.delete,
                             force=args.force, note=args.message,
                             with_children=args.with_children)
    except closeout.CloseError as ex:
        return _err("%s not closed: %s" % (e["name"], ex))
    for ln in rec.get("stopped") or []:
        print("wpk: %s" % ln, file=sys.stderr)
    for b in rec.get("bundles") or []:
        print("wpk: kept %d commit%s of %s in %s" % (
            b["commits"], "" if b["commits"] == 1 else "s", b["repo"], b["file"]),
            file=sys.stderr)
    if rec.get("deleted"):
        print("wpk: closed %s and deleted %s" % (e["name"], rec["folder"]), file=sys.stderr)
    else:
        print("wpk: closed %s; its folder stays at %s" % (e["name"], rec["folder"]),
              file=sys.stderr)
    return 0


def _closed_rec(key):
    """The closed record ``key`` names: its id, or a name (the newest)."""
    from . import closeout
    return closeout.get_closed(key) or next(
        (r for r in closeout.closed() if r.get("name") == key), None)


def cmd_closed(args) -> int:
    """wpk closed [reopen|forget|delete ID]: the closed packets."""
    import json
    from . import closeout
    if not args.op:
        rs = closeout.closed()
        if args.json:
            print(json.dumps(rs, indent=2, default=str))
            return 0
        for r in rs:
            where = "deleted" if r.get("deleted") else r.get("folder", "")
            print("%-40s %s  %-8s %s" % (r["id"], r.get("closed", ""), r.get("lifecycle", ""),
                                        where))
        return 0
    if not args.id:
        return _err("which closed packet? (an id from `wpk closed`, or a name)")
    rec = _closed_rec(args.id)
    if rec is None:
        return _err("no closed packet %r" % args.id)
    try:
        if args.op == "reopen":
            e = closeout.reopen(rec["id"])
            print("wpk: %s is back on board %s" % (e["name"], e.get("board") or "main"),
                  file=sys.stderr)
        elif args.op == "forget":
            closeout.forget(rec["id"])
            print("wpk: forgot %s; its runs stay in history" % rec["id"], file=sys.stderr)
        else:
            closeout.delete_folder(rec, force=args.force)
            print("wpk: deleted %s" % rec["folder"], file=sys.stderr)
    except closeout.CloseError as ex:
        return _err(str(ex))
    return 0


def cmd_outstanding(args) -> int:
    """wpk outstanding: what is outstanding in a packet (docs/close-remove-plan.md)."""
    import json
    from . import closeout, registry
    if args.all or args.board:
        es = [e for e in registry.entries() if args.all or registry.board_of(e) == args.board]
        res = [closeout.check(e) for e in es]
        if args.json:
            print(json.dumps(res, indent=2, default=str))
        else:
            for r in res:
                print("%-28s %s" % (r["name"], closeout.summary(r)))
        return max([closeout.code(r) for r in res] or [0])
    e = _entry_of(args.target or os.environ.get("WPK_WPID") or ".")
    if e is None:
        return _err("no registered project for %r" % (args.target or "."))
    r = closeout.check(e)
    print(json.dumps(r, indent=2, default=str) if args.json else closeout.render(r))
    return closeout.code(r)


def cmd_board(args) -> int:
    """Boards of the dash (docs/boards.md)."""
    from . import registry
    try:
        if args.op == "new":
            registry.new_board(args.name, args.title)
            print("Made board %s" % args.name)
        elif args.op == "rm":
            moved = registry.delete_board(args.name)
            print("Deleted board %s%s" % (args.name, "; moved %s to %s" % (
                ", ".join(moved), registry.DEFAULT_BOARD) if moved else ""))
        elif args.op == "move":
            was = registry.move(args.name, args.board)
            print("%s is on %s already" % (args.name, args.board) if was == args.board else
                  "Moved %s from %s to %s" % (args.name, was, args.board))
        elif args.op == "set":
            ch = {}
            for kv in args.pairs:
                k, eq, v = kv.partition("=")
                if not eq:
                    return _err("%s: give key=value" % kv)
                ch[k.strip()] = v.strip()
            done = registry.set_board(args.name, ch)
            print("Set %s on %s" % (", ".join(done), args.name) if done else "nothing to change")
        elif args.op == "show":
            b = registry.board(args.name)
            if b is None:
                return _err("no board named %r" % args.name)
            print("board    %s%s" % (args.name, " (%s)" % b["title"] if b.get("title") else ""))
            print("packets  %s" % (registry.packet_dir(args.name) or
                                   "not set (here, or the last packet's folder)"))
            n = registry.notes_path(args.name)
            print("notes    %s%s" % (n, "" if os.path.isfile(n) else " (none yet)"))
            print("repos    %s" % (", ".join("@" + r["name"] for r in registry.repos(args.name))
                                   or "-"))
        else:
            bs = registry.boards()
            on = [b["name"] for b in bs]
            es = registry.entries()
            for b in bs:
                ps = [e["name"] for e in es if registry.board_of(e, on) == b["name"]
                      and not e.get("within")]
                print("%-20s %s" % (b["name"], ", ".join(ps) or "-"))
    except registry.BoardError as e:
        return _err(str(e))
    return 0


def _here_board():
    """The board of the packet this session is in (``lineage.here``), or None."""
    from . import lineage, registry
    me = lineage.here()
    return registry.board_of(me[0]) if me else None


def cmd_repos(args) -> int:
    import json
    from . import registry
    rs = registry.repos(args.board or _here_board())
    if args.json:
        print(json.dumps(rs, indent=1))
        return 0
    if not rs:
        print("No repos. Add [[repo]] (name, url, aliases, ref, branch_prefix) to config.toml "
              "or boards/<board>.toml (docs/agent-dispatch.md §4.1).")
    for r in rs:
        print("@%-20s %s%s" % (r["name"], r["url"], " (%s)" % r["scope"]
                               if r["scope"] == "board" else ""))
        extra = [("aliases", ", ".join(r.get("aliases") or ())), ("ref", r.get("ref")),
                 ("branches", (r.get("branch_prefix") or "") + "<name>"
                  if r.get("branch_prefix") else ""), ("upstream", r.get("upstream")),
                 ("notes", r.get("notes"))]
        for k, v in extra:
            if v:
                print("    %-9s %s" % (k, v))
    return 0


def _template_line(t):
    key = t.key_params()
    return "%-20s %s%s%s" % (t.name, t.title, "  [asks: %s]" % ", ".join(key) if key else "",
                             " (board)" if t.scope == "board" else
                             " (package %s)" % t.owner if t.scope == "package" else "")


def cmd_template(args) -> int:
    """Task templates (docs/prompt-intake.md §4)."""
    import json
    from . import registry, templates
    board = getattr(args, "board", None) or _here_board() or registry.DEFAULT_BOARD
    if args.op in (None, "list"):
        ts, broken = templates.scan(board)
        if args.json:
            print(json.dumps({"board": board, "templates": [t.as_dict() for t in ts],
                              "broken": [str(e) for e in broken]}, indent=1))
            return 0
        if not ts and not broken:
            print("No templates for board %s. Put <name>%s files in %s or %s, "
                  "or install a package that provides some "
                  "(docs/prompt-intake.md §4)." % (board, templates.SUFFIX,
                                                    templates.global_dir(),
                                                    templates.board_dir(board)))
        for t in ts:
            print(_template_line(t))
        for e in broken:
            print("broken: %s" % e, file=sys.stderr)
        return 1 if broken else 0
    if args.op == "show":
        t = templates.get(args.name, board)
        if t is None:
            names = [x.name for x in templates.templates(board)]
            print("wpk: no template %r on board %s%s" % (
                args.name, board, "; there are: " + ", ".join(names) if names else ""),
                file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(dict(t.as_dict(), spec=t.spec, prompt=t.prompt_text()),
                             indent=1))
            return 0
        print("%s: %s\n  %s (%s)\n  starter: %s%s" % (
            t.name, t.title, t.path,
            "package " + t.owner if t.scope == "package" else t.scope, t.starter,
            "\n  board: " + t.board if t.board else ""))
        if t.spec.get("help"):
            print("  " + t.spec["help"])
        if t.params:
            print("\nParameters (* asked):")
            key = set(t.key_params())
            for n, d in t.params.items():
                d = d if isinstance(d, dict) else {}
                print("  %s %-14s %-8s%s%s" % (
                    "*" if n in key else " ", n, d.get("kind", "text"),
                    " default " + json.dumps(d["default"]) if "default" in d else "",
                    "  " + d["help"] if d.get("help") else ""))
        print("\nPrompt:\n")
        print(t.prompt_text().rstrip("\n"))
        return 0
    # check
    if args.paths:
        files = [("global", None, p) for p in args.paths]
    else:
        files = templates.every_file()
    errors = 0
    for scope, owner, p in files:
        try:
            t = templates.load(p, scope, owner)
        except templates.TemplateError as e:
            print("%s: error: %s" % (e.path + ":" + str(e.line), e.msg))
            errors += 1
            continue
        probs = templates.check(t)
        for line in templates.report(t, probs):
            print(line)
        errors += sum(1 for x in probs if x.level == "error")
    if not files:
        print("No template files (%s, %s)." % (templates.global_dir(),
                                               templates.board_dir("<board>")))
    elif not errors:
        print("%d template%s checked: no errors." % (len(files), "" if len(files) == 1
                                                     else "s"))
    return 1 if errors else 0


def context(board):
    """``wpk context``: what a session making packets should know (§4.2)."""
    from . import lineage, registry, schema
    try:
        ds = dict(schema.DISPATCH_DEFAULTS, **(registry.load_config_file().get("dispatch")
                                               or {}))
    except registry.ConfigError:
        ds = dict(schema.DISPATCH_DEFAULTS)
    names = [b["name"] for b in registry.boards()]
    return {"board": board, "boards": names,
            "packet_dir": registry.packet_dir(board),
            "packet_dirs": {n: registry.packet_dir(n) for n in names},
            "notes": registry.notes(None).strip(), "notes_path": registry.notes_path(None),
            "board_notes": registry.notes(board).strip(),
            "board_notes_path": registry.notes_path(board),
            "repos": registry.repos(board), "max_batch": ds["max_batch"],
            "here": (lineage.here() or (None, None))[1]}


def cmd_context(args) -> int:
    import json
    from . import registry
    board = args.board or _here_board() or registry.DEFAULT_BOARD
    if registry.board(board) is None:
        return _err("no board named %r" % board)
    c = context(board)
    if args.json:
        print(json.dumps(c, indent=1))
        return 0
    print("# Board: %s (boards: %s)" % (board, ", ".join(c["boards"])))
    print("New packets go in: %s" % (os.path.join(c["packet_dir"], "<name>") if c["packet_dir"]
                                     else "not set: pass dir= (or set [packets] root)"))
    others = [n for n in c["boards"] if n != board]
    if others:
        print("Other boards' packets go in:")
        for n in others:
            d = c["packet_dirs"][n]
            print("  %s: %s" % (n, os.path.join(d, "<name>") if d else "not set: pass dir="))
    print("At most %d packets at once." % c["max_batch"])
    for title, text, path in (("Your notes", c["notes"], c["notes_path"]),
                              ("Board notes (%s)" % board, c["board_notes"],
                               c["board_notes_path"])):
        print("\n## %s\n" % title)
        print(text if text else "(none: %s)" % path)
    print("\n## Repos (clone=@name)\n")
    if not c["repos"]:
        print("(none: [[repo]] in config.toml or boards/%s.toml)" % board)
    for r in c["repos"]:
        print("- @%s: %s%s%s%s" % (r["name"], r["url"], "; also called: " + ", ".join(
            r["aliases"]) if r.get("aliases") else "", "; base " + r["ref"] if r.get("ref")
            else "", "; branches " + r["branch_prefix"] + "<name>" if r.get("branch_prefix")
            else ""))
        if r.get("notes"):
            print("  %s" % r["notes"])
    return 0


def cmd_guard(args) -> int:
    """wpk guard install|remove|status|allow (docs/sub-packets.md §5)."""
    from . import guard, registry
    try:
        if args.op == "allow":
            if guard.is_agent():
                return _err("only the owner allows a guarded push: run this in your own "
                            "terminal, not through an agent")
            what = "pr:" if args.pr else args.branch
            if not what:
                b = guard._current(os.getcwd())[0]
                if b is None:
                    return _err("which branch? Name it, or run this in its clone")
                what = b
            guard.allow(what)
            print("agents may %s once, within the hour" % (
                "open or change a pull request" if args.pr else "push %s" % what))
            return 0
        if args.op == "install":
            guard.install()
        elif args.op == "remove":
            guard.remove()
        st = guard.status()
    except (guard.Refused, OSError, ValueError) as ex:
        return _err(str(ex))
    if not st["repos"]:
        print("no repos guarded: list them in %s" % os.path.join(registry.home(), guard.FILE))
    for r in st["repos"]:
        print("%s: no agent pushes or pull requests; %s: no agent pushes to branches with "
              "an open pull request" % (r["upstream"], ", ".join(r["forks"])))
    print("git pre-push hook: %s\nyour Claude Code sessions: %s\nrunner steps: always" % tuple(
        "on" if st[k] else "off (wpk guard install)" for k in ("git", "claude")))
    return 0


def cmd_deliver(args) -> int:
    from . import deliver, executor, project, registry
    e = registry.get(args.target) or _entry_of(args.target)
    if e is None:
        return _err("no project %s" % args.target)
    try:
        if args.now:
            r = deliver.run(e["name"], by=executor._who())
            print(r["msg"])
            return 0 if r["ok"] else 1
        if args.off:
            print("delivery cancelled" if deliver.off(e["name"], by=executor._who())
                  else "%s had no delivery" % e["name"])
            return 0
        if args.set:
            d = {"do": args.set}
            if args.gate:
                d["gate"] = args.gate

            def put(t):
                if t.get("deliver") == d:
                    return []
                t["deliver"] = d
                return ["deliver: %s" % args.set]
            try:
                project.change_settings(e["path"], put, executor._who())
            except project.ProjectError as ex:
                return _err(str(ex))
    except deliver.DeliverError as ex:
        return _err(str(ex))
    b = deliver.badge(e)
    print(b["text"] if b else "%s: no delivery ([deliver] not set)" % e["name"])
    return 0


def cmd_kickoff(args) -> int:
    """Take the packet's kickoff and start a Claude (or Codex) session with it."""
    import shutil
    from . import ide, layout, registry
    from .project import project_of
    from .tomlio import load_toml
    t = args.target or os.environ.get("WPK_WPID") or "."
    try:
        proj = project_of(registry.resolve(t))
    except (registry.LookupFailed, OSError) as ex:
        return _err(str(ex))
    if proj is None:
        return _err("%s is not in a packet" % t)
    text = ide.take_kickoff(proj)
    if text is None:
        print("No kickoff waiting (it was taken). `wpk show %s` shows where it stands." % t)
        return 0
    try:
        harness = registry.load_config().get("harness") or "claude"
        harness = load_toml(os.path.join(proj, "project.toml")).get("harness") or harness
    except Exception:                   # noqa: BLE001
        harness = "claude"
    exe = shutil.which(harness if harness in ("claude", "codex") else "claude")
    if args.print or exe is None:
        print(text, end="")
        if exe is None and not args.print:
            print("\n(%s is not on the PATH: give it the text above)" % harness, file=sys.stderr)
        return 0
    os.chdir(layout.packet_folder(proj))
    os.execv(exe, [exe, text])


def cmd_resolve(args) -> int:
    """Start a fresh session that walks you through a packet's open questions
    (docs/question-ux-plan.md §2)."""
    from . import ide, layout, registry, resolve
    from .project import project_of
    try:
        pkt = _packet(args.target)
    except registry.LookupFailed as ex:
        return _err(str(ex))
    proj = project_of(pkt.path)
    if proj is None:
        return _err("%s is not in a project" % pkt.wpid[:8])
    harness, exe = resolve.harness(proj)
    argv = resolve.argv(exe or harness, harness, pkt, proj, ide.wpk_command())
    if argv is None:
        print("%s has no open questions. `wpk show %s` shows where it stands."
              % (pkt.wpid[:8], pkt.wpid[:8]))
        return 0
    if args.print or exe is None:
        print(argv[-1], end="")
        if exe is None and not args.print:
            print("\n(%s is not on the PATH: give it the text above)" % harness, file=sys.stderr)
        return 0
    os.chdir(layout.packet_folder(proj))
    os.execve(exe, argv, resolve.env(os.environ, pkt.wpid))


def cmd_pr(args) -> int:
    """Hand a packet back to its forge: push its branch, open a pull request."""
    from . import pr
    try:
        r = pr.open_pr(args.project, draft=args.draft, dry_run=args.dry_run)
    except pr.PRError as e:
        return _err(str(e))
    if args.dry_run:
        print("would push %s (%d commit%s) to %s:%s and open a pull request into %s:" % (
            r["branch"], r["ahead"], "" if r["ahead"] == 1 else "s", r["forge"], r["repo"],
            r["base"]))
        print("\n# %s\n\n%s" % (r["title"], r["body"]))
        return 0
    pr.forget_failure(args.project)
    print("%s %s: %s" % ("opened" if r["new"] else "pushed; already open:",
                         "draft" if r.get("draft") else "pull request", r["url"]))
    return 0


def cmd_docs(args) -> int:
    """Sphinx docs in the project's work: list them, build them, open the newest
    (docs/sphinx-docs-v1.md)."""
    import datetime
    import webbrowser
    from . import docs, setup
    try:
        tg = setup.target(args.project or os.getcwd())
    except setup.SetupError as e:
        return _err(str(e))
    cfg = docs.settings(tg.proj)
    sets = docs.detect(tg.proj, cfg=cfg)
    if not sets:
        print("no Sphinx docs found in %s's work (set [docs] source in project.toml "
              "if they are somewhere unusual)" % tg.name)
        return 0
    code = 0
    for ds in sets:
        if args.build and (args.force or docs.is_stale(ds)):
            print("%s/%s: building %s ..." % (ds.entry, ds.name, ds.src), flush=True)
            rec = docs.build(ds, cfg, by="cli")
            if rec is None:
                print("  a build of it is under way already")
            elif rec["result"] == "failed":
                code = 1
        st = docs.state(ds)
        b = st["built"]
        when = datetime.datetime.fromtimestamp(b["end"]).strftime("%Y-%m-%d %H:%M") \
            if b else ""
        what = "building" if st["building"] else (
            "never built" if not b else "%s %s%s%s" % (
                b["result"], when, " (%d warnings)" % b["warnings"] if b["warnings"] else "",
                ": " + b["why"] if b.get("why") else ""))
        print("%s/%s  %s  %s%s" % (ds.entry, ds.name, st["rel"], what,
                                   ", stale" if st["stale"] and not st["building"] else ""))
        index = os.path.join(ds.html, "index.html")
        if st["has_html"]:
            print("  %s\n  board: /p/%s/docs/%s/%s/" % (index, tg.name, ds.entry, ds.name))
            if args.open:
                webbrowser.open("file://" + index)
        elif b:
            print("  log: %s" % os.path.join(ds.out, "build.log"))
    return code


def cmd_seen(args) -> int:
    """Finished projects no one has looked at (docs/overview-recent.md): list them,
    or mark them seen, as opening them on the board does."""
    from . import executor, layout, registry
    from .dash import data
    from .packet import Packet
    cols, _ = data.board()
    unread = sorted((c for c in data.all_cards(cols) if c["unread"]),
                    key=lambda c: c["unread"]["at"], reverse=True)
    if not args.projects and not args.all:
        for c in unread:
            u = c["unread"]
            print("%-8s %-24s %s  %s" % (u["kind"].upper(), c["name"], u["local"],
                                         (u["outcome"] or "").splitlines()[0][:80]
                                         if u["outcome"] else ""))
        if not unread:
            print("nothing finished that you have not seen")
        return 0
    names = [c["name"] for c in unread] if args.all else args.projects
    worst = 0
    for name in names:
        e = registry.get(name)
        if e is None:
            worst = _err("no project %s" % name)
            continue
        out = executor.mark_seen(Packet(layout.run_dir(e["path"], e["root"])))
        print("%s: %s" % (name, out.msg))
        worst = worst or out.code
    return worst


def cmd_watch(args) -> int:
    """Watchers on boards (docs/starters-v1.md): list them, or poll them now."""
    import datetime
    from . import watch
    if args.op != "poll":
        ws = watch.watchers()
        for w in ws:
            if w.get("problems"):
                print("%s: bad [[watch]]: %s" % (w["board"], "; ".join(w["problems"])))
                continue
            s = watch.load_state(w)
            when = datetime.datetime.fromtimestamp(s["polled"]).strftime("%Y-%m-%d %H:%M") \
                if s.get("polled") else "never"
            print("%s/%s%s  every %s  polled %s  made %d%s" % (
                w["board"], w["name"], "" if w.get("enabled", True) else " (off)",
                w.get("every", "15m"), when, len(s["seen"]),
                ", %d failing" % len(s["failed"]) if s["failed"] else ""))
            print("    %s%s -> %s" % (", ".join(w["repos"]), "  labels: " + ", ".join(
                w["labels"]) if w.get("labels") else "",
                w.get("dir") or "(the board's packet directory)"))
            for e in s.get("errors") or []:
                print("    error: %s" % e)
        if not ws:
            print("No watchers. Add [[watch]] to boards/<board>.toml (docs/starters-v1.md).",
                  file=sys.stderr)
        return 0
    try:
        ws = watch.find(args.which)
    except watch.WatchError as e:
        return _err(str(e))
    rc = 0
    for w in ws:
        r = watch.poll(w, dry_run=args.dry_run)
        for k in r["would"]:
            print("%s/%s: would make a packet for %s" % (w["board"], w["name"], k))
        for k, name in r["made"]:
            print("%s/%s: made %s for %s" % (w["board"], w["name"], name, k))
        for k in r["proposed"]:
            print("%s/%s: put %s in the Inbox" % (w["board"], w["name"], k))
        for k in r["cleared"]:
            print("%s/%s: %s passes again; its packet has a note" % (w["board"], w["name"], k))
        for k in r["old"] if args.dry_run else ():
            print("%s/%s: %s last failed before `since` (%s); left" % (
                w["board"], w["name"], k, w.get("since") or watch.SINCE))
        for k, e in r["failed"].items():
            print("%s/%s: %s: %s" % (w["board"], w["name"], k, e))
            rc = 1
        for e in r["errors"]:
            print("%s/%s: %s" % (w["board"], w["name"], e))
            rc = 1
        if not (r["would"] or r["made"] or r["proposed"] or r["cleared"] or r["failed"]
                or r["errors"]):
            print("%s/%s: nothing new" % (w["board"], w["name"]))
    return rc


def cmd_ps(args) -> int:
    from . import registry, views
    es = registry.entries()
    if args.project:
        es = [e for e in es if e["name"] == args.project]
        if not es:
            return _err("no registered project named %r" % args.project)
    elif not args.all:
        es = [e for e in es if not e.get("frozen")]
    lines = views.ps(es, show_all=args.all, raw=args.raw)
    for line in lines:
        print(line)
    if not lines:
        print("No open projects%s." % ("" if args.all else " (--all shows those done)"),
              file=sys.stderr)
    return 0


def cmd_show(args) -> int:
    from . import registry, views
    try:
        pkt = _packet(args.target)
        if args.dispatched:             # docs/agent-dispatch.md §5.2
            from . import starters
            got = starters.dispatched([pkt.wpid])
            if not got:
                print("%s has no sub-packets" % pkt.wpid[:8])
            for d in got:
                print("%-24s %-12s %s%s%s" % (d["name"], d["state"], d["board"],
                                              "  " + d["batch"] if d["batch"] else "",
                                              "  " + d["deliver"] if d["deliver"] else ""))
            return 0
        for line in views.show(pkt):
            print(line)
    except (registry.LookupFailed, OSError) as e:
        return _err(str(e))
    return 0


def cmd_report(args) -> int:
    from . import registry, views
    try:
        for line in views.report_lines(_packet(args.target)):
            print(line)
    except (registry.LookupFailed, OSError) as e:
        return _err(str(e))
    return 0


def cmd_log(args) -> int:
    from . import registry, views
    try:
        for line in views.log(_packet(args.target), step=args.step):
            print(line)
    except (registry.LookupFailed, OSError) as e:
        return _err(str(e))
    return 0


def cmd_admin(args) -> int:
    """pause / resume: one packet, or every packet of a project."""
    from . import executor, registry, views
    from .packet import Packet
    op = args.cmd
    if op in ("resume", "handoff") and _owners_only("hand a packet off"):
        return 2
    e = registry.get(args.target)
    if e is None and os.path.isfile(os.path.join(args.target, "project.toml")):
        from .project import load_project
        try:
            d = load_project(args.target)
        except Exception as ex:
            return _err(str(ex))
        e = {"name": d["name"], "path": os.path.abspath(args.target), "root": d["root"]}
    if e is None:
        try:
            pkts = [_packet(args.target)]
        except registry.LookupFailed as ex:
            return _err(str(ex))
    else:
        want = {"pause": ("RUNNABLE", "SLEEPING"), "resume": ("NEEDS_INPUT", "PAUSED"),
                "handoff": ("NEEDS_INPUT", "PAUSED", "FAILED")}[op]
        pkts = [p for _, p, m, _ in views.packets(e["path"], e["root"])
                if m is not None and m["state"] in want]
        if not pkts:
            print("wpk: nothing to %s in %s" % (op, e["name"]), file=sys.stderr)
            return 0
    note = None
    if op == "handoff":
        if args.note_file == "-":
            note = sys.stdin.read()
        elif args.note_file:
            try:
                with open(args.note_file, encoding="utf-8") as fp:
                    note = fp.read()
            except OSError as ex:
                return _err(str(ex))
        else:
            note = args.message
        note = _first_instruction(pkts, note)
    if op in ("resume", "handoff") and not args.force:
        refused = _setup_guard(pkts)
        if refused:
            return refused
    code = 0
    for p in pkts:
        out = executor.admin(Packet(p.path), op, note=note,
                             defer=bool(getattr(args, "after_me", False)))
        print("wpk: %s" % out.msg, file=sys.stderr)
        code = max(code, out.code)
        if op == "pause" and out.code == 0:
            _cancel_pending(p.wpid)
    if op in ("resume", "handoff") and code == 0:
        _poke()
    return code


def _first_instruction(pkts, note):
    """Handing off a packet that never had an instruction (you started it yourself,
    docs/collaboration.md W1): the note is its instruction. Returns the note left."""
    from . import project, setup
    from .project import project_of
    if len(pkts) != 1 or not (note or "").strip():
        return note
    try:
        meta = pkts[0].load_status()[0]
        if not project.held_for_setup(meta):
            return note
        tg = setup.target(project_of(pkts[0].path))
        if setup.instruction(tg)[0].strip():
            return note
        setup.instruct(tg, note)
    except Exception:                   # noqa: BLE001: then it goes as a note, as before
        return note
    return None


def _entry_of(target):
    """The registered project ``target`` (a name, WPID or directory) is in, or None."""
    from . import registry
    from .project import project_of
    e = registry.get(target)
    if e is not None:
        return e
    try:
        proj = project_of(registry.resolve(target))
    except (registry.LookupFailed, OSError):
        return None
    return next((x for x in registry.entries() if proj and os.path.realpath(x["path"])
                 == os.path.realpath(proj)), None)


def cmd_take(args) -> int:
    """take / release: one packet, for the studio (docs/studio-plan.md P0.1)."""
    from . import executor, registry
    try:
        pkt = _packet(args.target)
    except registry.LookupFailed as ex:
        return _err(str(ex))
    if args.cmd == "take":
        out = executor.take(pkt)
        if out.code == 0 and executor.taking(pkt) is None:
            _cancel_pending(pkt.wpid)
    else:
        out = executor.release(pkt, how="hold" if args.hold else "resume", force=args.force)
    print("wpk: %s" % out.msg, file=sys.stderr)
    return out.code


def cmd_mark(args) -> int:
    """wpk done | reopen | drop | autonomy (docs/collaboration.md §4.1, §4.4)."""
    from . import executor, registry
    try:
        pkt = _packet(args.target)
    except registry.LookupFailed as ex:
        return _err(str(ex))
    out = executor.mark(pkt, args.cmd, note=getattr(args, "message", None),
                        autonomy=getattr(args, "mode", None), review=getattr(args, "review", None))
    print("wpk: %s" % out.msg, file=sys.stderr)
    return out.code


def cmd_plan(args) -> int:
    """wpk plan [target] --priority ... (docs/collaboration.md §9.2)."""
    from . import planning, registry
    e = _entry_of(args.target) if args.target and args.target != "." else None
    if e is None:
        try:
            e = _entry_of(_packet(args.target).path)
        except registry.LookupFailed as ex:
            return _err(str(ex))
    if e is None:
        return _err("not a registered project")
    changes = {k: getattr(args, k) for k in planning.KEYS if getattr(args, k) is not None}
    try:
        if changes:
            got = planning.set_(e, changes, entries=registry.entries(), force=args.force)
        else:
            got = planning.get(e)
    except planning.PlanError as ex:
        return _err(str(ex))
    for k in planning.KEYS:
        if got.get(k) not in (None, []):
            print("%-10s %s" % (k + ":", ", ".join(got[k]) if isinstance(got[k], list)
                                else got[k]))
    return 0


def cmd_todo(args) -> int:
    """wpk todo "text" | --list | --drop ID (docs/collaboration.md §9.6)."""
    from . import inbox, registry
    h = registry.home()
    if args.drop:
        return 0 if inbox.drop(h, args.drop) else _err("no item %s" % args.drop)
    if args.list or not args.text:
        for d in inbox.items(h):
            print("%s  %s" % (d["id"], d["text"].splitlines()[0]))
        return 0
    try:
        e = _entry_of(_packet(None).path)
    except Exception:                   # noqa: BLE001: captured from outside a packet
        e = None
    try:
        d = inbox.add(h, " ".join(args.text), source="cli", project=e["name"] if e else None,
                      board=args.board)
    except ValueError as ex:
        return _err(str(ex))
    print("wpk: captured %s" % d["id"], file=sys.stderr)
    return 0


def cmd_schedule(args) -> int:
    """``wpk schedule``: run a command or a step every so often (docs/schedules.md)."""
    from . import registry, schedules
    from .project import project_of
    from .sched.home_lease import poke
    op = args.op or "list"
    if op not in ("list", "show") and _owners_only("%s a schedule" % op):
        return 2
    try:
        proj = project_of(_packet(args.packet).path)
        if proj is None:
            return _err("that packet is in no project")
        if op == "list":
            print("\n".join(schedules.lines(proj)))
            return 0
        if op == "add":
            cmd = args.command
            schedules.add(proj, {
                "name": args.name, "every": args.every, "command": cmd, "step": args.step,
                "cwd": args.cwd, "size": args.size, "time": args.time, "output": args.output,
                "notify": args.notify}, replace=args.replace)
        elif op == "rm":
            schedules.remove(proj, args.name)
            print("removed schedule %s; the record of its runs stays" % args.name)
            return 0
        elif op in ("pause", "resume"):
            if not schedules.pause(proj, args.name, op == "pause"):
                print("%s is %s already" % (args.name, "paused" if op == "pause" else "on"))
        elif op == "run":
            schedules.ask(proj, args.name)
            print("%s will run now" % args.name if poke() else
                  "%s will run at the scheduler's next pass (wpk serve, or wpk tick)" % args.name)
            return 0
        d = schedules.get(proj, args.name)
        r = next(r for r in schedules.rows(proj) if r["name"] == d["name"])
        print("%s: %s, every %s%s\n  %s\n  in %s" % (
            r["name"], r["status"], r["every"], ", next %s" % r["next"] if r["next"] else "",
            r["what"], schedules.folder(proj, d)))
        print("  notify: %s%s" % (d.get("notify", "board"), "; output: %s" % ", ".join(d["output"])
                                  if d.get("output") else ""))
        if op == "show":
            tz = schedules._zone(schedules._tz(proj))
            if r["run_text"]:
                print("  now: %s" % r["run_text"])
            got = schedules.runs(proj, args.name, args.lines)
            for x in got:
                print("  %3d  %s%s" % (x["n"], schedules.run_text(x, tz),
                                       " (on %s)" % x["host"] if x.get("host") else ""))
            if got and got[0].get("tail"):
                print("\nThe end of run %d's output:\n%s" % (got[0]["n"], got[0]["tail"]))
        elif op == "add":
            poke()                      # it may be due before wpkd would next look
    except (schedules.ScheduleError, registry.LookupFailed, registry.ConfigError, ValueError,
            OSError) as e:
        return _err(str(e))
    return 0


def cmd_run(args) -> int:
    from . import jobs
    cmd = list(args.command)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    proj = os.environ.get("WPK_PROJECT_DIR")
    if not (proj and os.path.isfile(os.path.join(proj, "project.toml"))):
        proj = None
    try:
        return jobs.run(cmd, proj=proj)
    except jobs.JobError as e:
        print("wpk run: %s" % e, file=sys.stderr)
        return 2


def cmd_job(args) -> int:
    """``wpk job``: long jobs a packet sleeps on (docs/long-jobs.md)."""
    import time as _time
    from . import longjobs, registry, schema
    if args.op == "exec":
        return longjobs.execute(args.dir)
    try:
        if args.op == "signal":
            longjobs.say(args.text)
            return 0
        pkt = _packet(args.packet)
        if args.op == "ls":
            print("\n".join(longjobs.lines(pkt)))
            return 0
        if args.op == "submit":
            cmd = args.command[1:] if args.command[:1] == ["--"] else args.command
            r = longjobs.submit(pkt, cmd, schema.parse_duration(args.time) if args.time else None,
                                args.name, args.size, args.cpus, args.mem)
            end = _time.monotonic() + args.wait
            while r["state"] in (longjobs.QUEUED, longjobs.SUBMITTING) and not r.get("why") and \
                    _time.monotonic() < end:
                _time.sleep(0.5)
                r = longjobs.find(pkt, r["id"]) or r
            print("job %s (%s): %s%s\nlog: %s/log\nTo sleep until it ends: `resume: wait job %s`" % (
                r["name"], r["id"], longjobs.state_text(r), " (%s job %s)" % (r["backend"], r["ref"])
                if r.get("ref") else "", longjobs._dir(r), r["name"]))
            return 1 if r["state"] == longjobs.ENDED and r["how"] == "refused" else 0
        r = longjobs.find(pkt, args.name)
        if r is None:
            return _err("no job %s; `wpk job ls` lists them" % args.name)
        if args.op == "cancel":
            print("cancelling job %s" % r["name"] if longjobs.cancel(r, os.environ.get("USER"))
                  else "job %s has ended: %s" % (r["name"], longjobs.state_text(r)))
        elif args.op == "log":
            print(longjobs.tail(r, args.lines))
        else:
            print("%s: %s" % (r["name"], longjobs.state_text(r)))
            for s in longjobs.signals(r)[-5:]:
                print("  %s: %s" % (s["t"], s["text"]))
            print("  %s\n  in %s\n  log %s/log" % (longjobs.command(r), r["cwd"], longjobs._dir(r)))
    except (longjobs.LongJobError, registry.LookupFailed, ValueError, OSError) as e:
        return _err(str(e))
    return 0


def cmd_statusline(args) -> int:
    from . import statusline
    print(statusline.line(sys.stdin))
    return 0


def cmd_brief(args) -> int:
    """wpk brief [--rebuild] [--day D] (docs/collaboration.md §9.4)."""
    import time as _time
    from . import brief, registry
    h = registry.home()
    day = args.day or _time.strftime("%Y-%m-%d")
    b = brief.load(h, day)
    if args.rebuild or (b is None and not args.day):
        b = brief.build(h, agent=False if args.no_agent else None)
    if b is None:
        return _err("no brief for %s" % day)
    print(brief.render(b))
    return 0


def cmd_shutdown(args) -> int:
    """wpk shutdown: what to do before you stop (docs/collaboration.md §9.5)."""
    from . import brief, registry
    s = brief.shutdown(registry.home())
    print("Checkpoint what you were working on:")
    for c in s["open"] or ():
        print("  %s  (wpk checkpoint %s -m ...)" % (c["name"], c["name"]))
    if not s["open"]:
        print("  nothing open")
    print("Could run overnight (wpk handoff <name> --after-me):")
    for c in s["night"] or ():
        print("  %s: %s" % (c["name"], c["intent"]))
    if not s["night"]:
        print("  nothing ready")
    print("Tomorrow's first (wpk plan <name> --priority now --rank 1):")
    for c in s["tomorrow"][:3]:
        print("  %s" % c["name"])
    return 0


def cmd_hooks(args) -> int:
    """wpk hooks install|remove|status [target] (docs/collaboration.md §4.3)."""
    from . import ide, registry, sessionhooks
    from .project import project_of
    target = args.target or os.environ.get("WPK_PROJECT_DIR") or "."
    try:
        proj = project_of(registry.resolve(target))
    except (registry.LookupFailed, OSError, ValueError) as ex:
        return _err(str(ex))
    if proj is None:
        return _err("%s is not in a project" % target)
    e = {"path": proj}
    folder = sessionhooks.packet_folder(e)
    if folder is None:
        try:
            folders = ide.hook_folders(ide._resolve(proj))
        except ide.IdeError as ex:
            return _err(str(ex))
    else:
        folders = [folder]
    code = 0
    for f in folders:
        try:
            if args.op == "install":
                got = sessionhooks.install(f)
            elif args.op == "remove":
                got = sessionhooks.uninstall(f)
            else:
                got = sessionhooks.status(f)
        except (sessionhooks.HooksError, OSError) as ex:
            got, code = str(ex), 1
        print("%s: %s" % (os.path.join(f, sessionhooks.REL), got))
    return code


def cmd_checkpoint(args) -> int:
    """wpk checkpoint: where the packet stands, recorded as a step (docs/session-checkpoint.md §3)."""
    from . import checkpoint, registry
    try:
        pkt = _packet(args.target)
    except registry.LookupFailed as ex:
        return _err(str(ex))
    body = None
    if args.body == "-":
        body = sys.stdin.read()
    elif args.body:
        try:
            with open(args.body, encoding="utf-8") as fp:
                body = fp.read()
        except OSError as ex:
            return _err(str(ex))
    try:
        out, _ = checkpoint.record(pkt, args.message, body=body, next_action=args.next,
                                   ticks=args.tick or (), worker=args.worker)
    except checkpoint.CheckpointError as ex:
        return _err(str(ex))
    print("wpk: %s" % out.msg, file=sys.stderr)
    return out.code


def cmd_studio(args) -> int:
    """wpk studio open|close|status <packet> (docs/studio-plan.md S1.9);
    wpk studio exec|query|datasets (S2.2)."""
    from . import archived, executor, registry
    from .studio import model
    if args.op in ("exec", "query", "datasets"):
        return _studio_kernel(args)
    if args.op == "look":
        return _studio_look(args)
    if not args.target and args.op == "status":
        got = model.find(os.getcwd())          # in a studio's folder: that studio
        if got is not None:
            args.target = [got[1]]
    if len(args.target) != 1:
        return _err("wpk studio %s <packet>" % args.op)
    try:
        pkt = _packet(args.target[0])
    except registry.LookupFailed as ex:
        return _err(str(ex))
    proj = os.path.dirname(os.path.dirname(pkt.path))
    e = next((x for x in archived.entries() if os.path.realpath(x["path"]) ==
              os.path.realpath(proj)), None)
    if e is None:
        return _err("%s is not in a registered project" % pkt.wpid[:8])
    me = executor._who()
    try:
        if args.op == "open":
            st = model.open_studio(e, pkt.wpid, me)
            print("studio open on %s in %s (taken by %s)" % (pkt.wpid[:8], st["folder"],
                                                            st["taken_by"] or me))
            print("work in it on the board: /p/%s/%s/studio" % (e["name"], pkt.wpid))
        elif args.op == "close":
            out = model.close_studio(e, pkt.wpid, me, how="hold" if args.hold else "resume",
                                     summary=args.summary, force=args.force)
            print("wpk: %s%s" % (out["msg"], "; " + out["released"] if out["released"] else ""),
                  file=sys.stderr)
        else:
            st = model.state(e, pkt.wpid)
            s = st["session"]
            print("folder:  %s" % st["folder"])
            print("open:    %s" % ("yes, by %s" % s["by"] if s else "no"))
            print("taken:   %s" % (st["taken_by"] or ("being taken by %s" % st["taking"]
                                                       if st["taking"] else "no")))
            print("canvas:  %s" % (", ".join(a["path"] for a in st["canvas"]) or "empty"))
            print("before:  %d session%s" % (len(st["sessions"]),
                                             "" if len(st["sessions"]) == 1 else "s"))
    except model.StudioError as ex:
        return _err(str(ex))
    return 0


def _studio_look(args) -> int:
    """wpk studio look <path> [--part N]: the picture of a studio file, as the
    person sees it, through the board's renderer (docs/studio-plan.md S3.4)."""
    import json
    import urllib.error
    import urllib.request
    from . import registry
    from .studio import model, renders
    if len(args.target) != 1:
        return _err("wpk studio look <path> [--part N]")
    got = model.find(os.getcwd())
    if got is None:
        return _err("not in an open studio's folder: run this in the studio's folder")
    name, wpid, folder = got
    rel = os.path.relpath(os.path.abspath(args.target[0]), folder).replace(os.sep, "/")
    lst = renders.read_listener(registry.home())
    if not lst:
        return _err("the board is not running (or has no renderer): no pictures")
    req = urllib.request.Request(
        lst["url"] + "/_render/look", method="POST",
        data=json.dumps({"project": name, "wpid": wpid, "path": rel,
                         "part": args.part}).encode(),
        headers={"content-type": "application/json", renders.HEADER: lst["secret"]})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            out = json.loads(r.read())
    except urllib.error.HTTPError as ex:
        try:
            msg = json.loads(ex.read()).get("error")
        except ValueError:
            msg = None
        return _err(msg or "the renderer refused (%s)" % ex.code)
    except (OSError, ValueError) as ex:
        return _err("cannot reach the board's renderer: %s" % ex)
    n = out.get("parts") or 0
    for i, f in enumerate(out["files"]):
        what = ("part %d of %d" % (args.part or i + 1, n)) if n > 1 else "the picture"
        print("%s: %s" % (what, f))
    if out.get("size"):
        print("size: %dx%d px" % tuple(out["size"][:2]))
    if out.get("checks"):
        print("checks:")
        for c in out["checks"]:
            print("  %s: %s" % (c.get("check"), c.get("what")))
    else:
        print("checks: none flagged")
    print("Read the picture to see it.")
    return 0


def _studio_kernel(args) -> int:
    """exec, query and datasets: through the kernel of the studio whose folder
    holds the cwd."""
    from . import archived
    from .studio import data, kernel, model, render
    got = model.find(os.getcwd())
    if got is None:
        return _err("not in an open studio's folder: run this in the studio's folder")
    name, wpid, folder = got
    cfg = render.config()
    kw = dict(timeout=float(cfg["kernel_timeout_s"]), idle_s=60.0 * cfg["kernel_idle_minutes"])
    try:
        kernel.export_history(archived.get(name), folder)
    except Exception:  # noqa: BLE001  (history is a nicety; the kernel works without it)
        pass
    try:
        if args.op == "exec":
            if args.reset:
                kernel.call(folder, "reset", **kw)
            if args.file:
                with open(args.file, encoding="utf-8") as fp:
                    code = fp.read()
            else:
                code = " ".join(args.target)
                if code.strip() == "-":
                    code = sys.stdin.read()
            if not code.strip():
                return 0 if args.reset else _err("no code: wpk studio exec '<python>' or -f FILE")
            r = kernel.call(folder, "exec", code=code, **kw)
            for k, stream in (("stdout", sys.stdout), ("value", sys.stdout),
                              ("stderr", sys.stderr)):
                if r.get(k):
                    stream.write(r[k] if r[k].endswith("\n") else r[k] + "\n")
            return 0 if r.get("ok") else 1
        if args.op == "query":
            sql = " ".join(args.target).strip()
            if sql == "-":
                sql = sys.stdin.read()
            if not sql:
                return _err("no SQL: wpk studio query '<select ...>'")
            if args.out:
                fmt = "(FORMAT parquet)" if args.out.lower().endswith(".parquet") else "(HEADER)"
                r = kernel.call(folder, "query", sql="COPY (%s) TO %s %s" % (
                    sql.rstrip().rstrip(";"), data._lit(args.out), fmt), **kw)
                if not r.get("ok"):
                    return _err(r.get("error") or "the query failed")
                n = r["rows"][0][0] if r.get("rows") else "?"
                print("wrote %s rows to %s" % (n, args.out))
                return 0
            r = kernel.call(folder, "query", sql=sql, limit=args.limit, **kw)
            if not r.get("ok"):
                return _err(r.get("error") or "the query failed")
            if r["columns"]:
                print(data.text_table(r["columns"], r["rows"]))
                if r.get("more"):
                    print("(the first %d rows; --limit for more, or aggregate)" % args.limit)
            else:
                print("done")
            return 0
        files = []
        for dp, dns, fns in os.walk(folder):
            dns[:] = [d for d in dns if not d.startswith(".") and d not in (
                "packages", "node_modules", "__pycache__", "packets")]
            files += [os.path.relpath(os.path.join(dp, f), folder) for f in fns]
        r = kernel.call(folder, "datasets", files=files, **kw)
        if not r.get("ok"):
            return _err(r.get("error") or "datasets failed")
        for d in r["datasets"]:
            head = d["path"] + ("#" + d["table"] if d.get("table") else "")
            if d.get("error"):
                print("%s: %s" % (head, d["error"]))
                continue
            print("%s (%s rows)" % (head, d.get("rows", "?")))
            print("  " + ", ".join("%s %s" % (c["name"], c["type"]) for c in d["columns"]))
        return 0
    except kernel.KernelError as ex:
        return _err(str(ex))


def _cancel_pending(wpid):
    """A paused packet's job that is still waiting in the batch queue is withdrawn."""
    from .sched import authz, control
    for r in control.cancel_pending(wpid, authz.principal_cli()):
        print("wpk: cancelled its pending job %s" % r.id, file=sys.stderr)


def _setup_guard(pkts):
    """``resume``/``handoff`` of a root held for setup: refuse while doctor finds
    something missing (docs/setup.md §7)."""
    from . import setup
    from .project import held_for_setup
    for p in pkts:
        try:
            meta, _ = p.load_status()
            if not held_for_setup(meta):
                continue
            tg = setup.target(p.path)
        except Exception:
            continue
        checks = setup.readiness(tg, tools=False)
        miss = setup.missing(checks)
        if miss:
            print("wpk: %s is not set up yet:" % tg.name, file=sys.stderr)
            for c in miss:
                print("  %s %s" % (MARK["missing"], c.title), file=sys.stderr)
                for f in c.fix[:1]:
                    print("      " + f, file=sys.stderr)
            print("wpk: `wpk doctor %s` shows all checks; --force hands it off anyway"
                  % tg.name, file=sys.stderr)
            return 1
    return 0


# --- setup (docs/setup.md) -------------------------------------------------------

MARK = {"ok": "\u2713", "info": "\u00b7", "warn": "!", "missing": "\u2717"}


def _target(t):
    from . import setup
    return setup.target(t)


def _doctor_lines(tg, checks, verbose=False):
    from . import layout, setup
    meta = tg.status() or {}
    st = meta.get("state", "?") + (": %s" % meta["reason"] if meta.get("reason") else "")
    out = ["%s  %s   root %s  (%s)" % (tg.name, setup.tilde(tg.proj), tg.packet.wpid[:8], st)]
    for g in setup.GROUPS:
        cs = [c for c in checks if c.group == g]
        if not cs:
            continue
        head = g
        if g == "work" and not layout.is_packet_layout(tg.proj):
            head += "      " + setup.tilde(tg.work)
        out.append("")
        out.append(head)
        for c in cs:
            out.append("  %s %s" % (MARK[c.level], c.title))
            if c.level in ("warn", "missing") or verbose:
                if c.detail and (verbose or c.level == "missing"):
                    out.append("      " + c.detail)
                for f in c.fix:
                    out.append("      $ " + f)
    nm = len(setup.missing(checks))
    nw = sum(1 for c in checks if c.level == "warn")
    out.append("")
    out.append("%d missing, %d warning%s.  Next: %s" % (
        nm, nw, "" if nw == 1 else "s", setup.next_step(tg, checks)))
    return out


def cmd_doctor(args) -> int:
    import json
    from . import registry, setup
    if args.target is None:
        checks = setup._tools()
        rows = []
        for e in registry.entries():
            try:
                tg = setup.target(e["name"])
            except setup.SetupError as ex:
                rows.append({"name": e["name"], "error": str(ex)})
                continue
            cs = setup.readiness(tg, tools=False)
            rows.append({"name": tg.name, "missing": len(setup.missing(cs)),
                         "warnings": sum(1 for c in cs if c.level == "warn"),
                         "state": (tg.status() or {}).get("state"),
                         "next": setup.next_step(tg, cs)})
        if args.json:
            print(json.dumps({"tools": [c.to_json() for c in checks], "projects": rows},
                             indent=1))
        else:
            for c in checks:
                print("%s %s" % (MARK[c.level], c.title))
                for f in c.fix:
                    print("    $ " + f)
            for r in rows:
                if "error" in r:
                    print("%s %s: %s" % (MARK["missing"], r["name"], r["error"]))
                else:
                    print("%s %-20s %-10s %d missing, %d warnings%s" % (
                        MARK["missing" if r["missing"] else "ok"], r["name"], r["state"],
                        r["missing"], r["warnings"],
                        ("   next: " + r["next"]) if r["missing"] else ""))
        return 1 if any(c.level == "missing" for c in checks) else 0
    try:
        tg = _target(args.target)
        if args.run:
            setup.run_smoke(tg, echo=lambda m: print(m, file=sys.stderr))
    except setup.SetupError as e:
        return _err(str(e))
    checks = setup.readiness(tg)
    if args.fix:
        did = False
        for c in checks:
            if c.safe and c.level in ("warn", "missing") and c.fix:
                for f in c.fix:
                    r = setup.run_fix(f)
                    print("wpk: %s %s" % ("ran" if r.returncode == 0 else "FAILED:", f),
                          file=sys.stderr)
                    if r.returncode:
                        print((r.stderr or r.stdout).rstrip(), file=sys.stderr)
                        break
                did = True
        if did:
            checks = setup.readiness(tg)
    if args.json:
        print(json.dumps({"project": tg.name, "path": tg.proj, "packet": tg.packet.path,
                          "checks": [c.to_json() for c in checks],
                          "next": setup.next_step(tg, checks)}, indent=1))
    else:
        for line in _doctor_lines(tg, checks, verbose=args.verbose):
            print(line)
    return 1 if setup.missing(checks) else 0


def cmd_path(args) -> int:
    from . import setup
    try:
        tg = _target(args.target)
    except setup.SetupError as e:
        return _err(str(e))
    if args.packet:
        print(tg.packet.path)
    elif args.state:
        print(tg.state)
    elif args.work is not None:
        if args.work == "":
            print(tg.work)
        else:
            if args.work not in tg.entries():
                return _err("no %r in %s's work/ (there is: %s)" % (
                    args.work, tg.name, ", ".join(tg.entries()) or "nothing"))
            print(os.path.join(tg.work, args.work))
    else:
        print(tg.proj)
    return 0


def cmd_shell(args) -> int:
    from . import setup
    try:
        tg = _target(args.target)
    except setup.SetupError as e:
        return _err(str(e))
    repo = args.repo
    if repo is None and len(tg.entries()) == 1:
        repo = tg.entries()[0]
    if repo and repo not in tg.entries():
        return _err("no %r in %s's work/" % (repo, tg.name))
    d = setup.shell_dir(tg, repo)
    print("wpk: a shell in %s (exit to leave)" % setup.tilde(d), file=sys.stderr)
    import subprocess
    return subprocess.call(setup.shell_argv(tg), cwd=d, env=setup.shell_env(tg))


def _helper(args, fn) -> int:
    from . import setup
    try:
        tg = _target(args.target)
        msgs = fn(tg)
    except setup.SetupError as e:
        return _err(str(e))
    for m in msgs:
        print("wpk: %s" % m, file=sys.stderr)
    return 0


def cmd_add_input(args) -> int:
    from . import setup
    return _helper(args, lambda tg: setup.add_input(tg, args.files, force=args.force))


def cmd_add_smoke(args) -> int:
    from . import setup
    return _helper(args, lambda tg: setup.add_smoke(tg, args.command, args.repo))


def cmd_instruct(args) -> int:
    from . import setup

    def run(tg):
        if args.file == "-":
            text = sys.stdin.read()
        elif args.file:
            with open(args.file, encoding="utf-8") as fp:
                text = fp.read()
        else:
            body, _ = setup.instruction(tg)
            start = setup.template_text(tg, args.template) if args.template else body
            text = _edit(start, tg)
            if text is None:
                return ["unchanged"]
        return setup.instruct(tg, text)
    try:
        return _helper(args, run)
    except OSError as e:
        return _err(str(e))


def _edit(text, tg):
    """``text`` edited in ``$VISUAL``/``$EDITOR``; None if unchanged."""
    import shlex
    import subprocess
    import tempfile
    ed = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
    with tempfile.NamedTemporaryFile("w", suffix=".md", prefix="wpk-%s-" % tg.name,
                                     delete=False) as fp:
        fp.write(text)
    try:
        if subprocess.call(shlex.split(ed) + [fp.name]):
            return None
        with open(fp.name, encoding="utf-8") as f:
            new = f.read()
    finally:
        os.unlink(fp.name)
    return None if new == text else new


def cmd_setup(args) -> int:
    from . import setup
    if args.apply:
        if args.target is None:
            return _err("--apply needs a project")
        r = _helper(args, setup.apply)
        if r:
            return r
        args.run = args.fix = args.json = args.verbose = False
        return cmd_doctor(args)
    try:
        from .tui import setup_app
    except ImportError as e:
        return _err("wpk setup needs the tui extra: pip install 'work-packet[tui]' (%s)" % e)
    return setup_app.main(args.target)


def cmd_parent(args) -> int:
    """``wpk parent <packet> [<parent> | --none]`` (docs/sub-packets.md §2)."""
    from . import executor, lineage
    from .project import ProjectError
    e = _entry_of(args.target)
    if e is None:
        return _err("no packet %s" % args.target)
    if not args.parent and not args.none:
        p = lineage.parent(e)
        print("%s: %s" % (e["name"], "sub-packet of %s" % p["name"] if p else "no parent"))
        for k in lineage.subs(e):
            print("  sub-packet %s" % k["name"])
        return 0
    p = None
    if args.parent:
        p = _entry_of(args.parent)
        if p is None:
            return _err("no packet %s" % args.parent)
    try:
        got = lineage.set_parent(e, p, executor._who())
    except (lineage.LineageError, ProjectError) as ex:
        return _err(str(ex))
    print("%s: %s" % (e["name"], "; ".join(got) or "no change"))
    return 0


def cmd_note(args) -> int:
    from . import actions, lineage, registry
    if args.note_file == "-":
        text = sys.stdin.read()
    elif args.note_file:
        try:
            with open(args.note_file, encoding="utf-8") as fp:
                text = fp.read()
        except OSError as ex:
            return _err(str(ex))
    else:
        text = args.message
    try:
        pkt = _packet(args.target)
    except registry.LookupFailed as ex:
        return _err(str(ex))
    try:
        kind, src = lineage.sender(pkt, owner=args.owner)
    except lineage.LineageError as ex:
        return _err(str(ex))
    out = actions.note(pkt, text, wake=args.wake, kind=kind, src=src)
    print("wpk: %s" % out.msg, file=sys.stderr)
    if out.code == 0 and kind != "owner":
        print("wpk: sent as a note from %s%s, which cannot grant permissions%s" % (
            "the parent packet" if kind == "parent" else "another packet",
            " (%s)" % src if src else "", "" if os.environ.get("WPK_STEP") else
            "; if these are the user's own words, use --owner"), file=sys.stderr)
    return out.code


def cmd_fund(args) -> int:
    """``wpk fund <packet> [USD]`` (docs/managed-trees.md §6)."""
    from . import decisions, funding
    e = _entry_of(args.target)
    if e is None:
        return _err("no packet %s" % args.target)
    top = decisions.head(e)
    if top is None:
        return _err("%s is not in a managed project (`wpk set <its top packet> managed=true`)"
                    % e["name"])
    try:
        if args.usd is not None:
            if _owners_only("add money"):
                return 2
            f = funding.add(top, args.usd, args.gate, args.spent, args.report_at)
        else:
            f = funding.state(top)
    except ValueError as ex:
        return _err(str(ex))
    print("%s: %s" % (top["name"], f.text() + "; it reports at $%.2f" % f.report_at if f else
                      "no budget set: nothing stops its spending"))
    return 0


def cmd_tree(args) -> int:
    """``wpk tree <packet>`` (docs/managed-trees.md §7, docs/project-learning.md §6)."""
    from . import decisions, executor, ptree
    e = _entry_of(args.target)
    if e is None:
        return _err("no packet %s" % args.target)
    op = next((o for o in ("hold", "release", "freeze", "thaw") if getattr(args, o)), None)
    if op is None:
        if decisions.head(e) is not None:
            decisions.keep(e)
        v = ptree.view(e)
        import json
        print(json.dumps(v, indent=2) if args.json else ptree.text(v))
        return 0
    if _owners_only("%s a project" % op):
        return 2
    kw = {"reason": args.message} if op in ("hold", "freeze") else {}
    if op == "freeze":
        kw["force"] = args.force
    return _outcome(getattr(ptree, op)(e, executor._who(), **kw))


def cmd_rules(args) -> int:
    """``wpk rules <packet>`` (docs/project-learning.md §4)."""
    from . import decisions, rules
    e = _entry_of(args.target)
    top = decisions.head(e) if e else None
    if top is None:
        return _err("%s is not in a managed project" % args.target)
    if args.adopt is None and args.reject is None:
        print(rules.text(top))
        return 0
    if _owners_only("decide the project's rules"):
        return 2
    said = (rules.OWN + " " + args.message if args.message else "yes") \
        if args.adopt is not None else "no%s" % (": " + args.message if args.message else "")
    try:
        print(rules.decide(top, args.adopt if args.adopt is not None else args.reject, said))
    except (ValueError, OSError) as ex:
        return _err(str(ex))
    return 0


def cmd_decisions(args) -> int:
    """``wpk decisions <packet>`` (docs/project-learning.md §3)."""
    from . import decisions, trail
    e = _entry_of(args.target)
    if e is None:
        return _err("no packet %s" % args.target)
    top = decisions.head(e)
    if top is None and not args.dir:
        return _err("%s is not in a managed tree: `wpk set <its top packet> managed=true`, or "
                    "--dir to write somewhere else" % e["name"])
    top = top or e
    where = os.path.abspath(args.dir) if args.dir else decisions.folder(top)
    if args.overturn:
        if _owners_only("change a decision"):
            return 2
        if args.dir or not args.message:
            return _err("--overturn needs -m with the new answer, and takes no --dir")
        try:
            new, told = decisions.overturn(top, args.overturn.upper(), args.message)
        except ValueError as ex:
            return _err(str(ex))
        print("%s replaces %s; told %s" % (new, args.overturn.upper(), ", ".join(told)))
        return 0
    n = decisions.sync(top, where=where)
    print("%s: %d new; %s" % (top["name"], n, os.path.join(where, decisions.FILE)))
    code = 0
    if args.predict:
        made, bad, cost = decisions.predict(where, model=args.model)
        print("predicted %d ($%.2f)" % (made, cost))
        for b in bad:
            print("  failed: " + b, file=sys.stderr)
            code = 1
    print(decisions.report(where))
    print(trail.report(where, top["name"]))
    return code


def _text_arg(args):
    """-m TEXT, or --note-file F (- for stdin); None if neither."""
    if getattr(args, "note_file", None) == "-":
        return sys.stdin.read()
    if getattr(args, "note_file", None):
        with open(args.note_file, encoding="utf-8") as fp:
            return fp.read()
    return args.message


def _owners_only(what):
    """Refuse a runner step what only a person decides (docs/sub-packets.md §3): with
    check-ins, steps run with nobody there, and know other packets' names. A label,
    not a lock: a step that clears its environment gets past it."""
    if not os.environ.get("WPK_STEP"):
        return 0
    return _err("a runner step may not %s: that is the owner's. Ask with `ask:`, or send "
                "work the owner approved with `send:` in the memento" % what)


def cmd_request(args) -> int:
    from . import registry, requests
    if args.op in ("send", "done", "cancel") and _owners_only("%s a request" % args.op):
        return 2
    if args.op == "sync":
        for e, msg in requests.sync():
            print("%s %s: %s" % (e["from"]["wpid"][:8], e["id"], msg))
        return 0
    if args.op == "list":
        wpid = None
        if args.target:
            try:
                wpid = _packet(args.target).wpid
            except registry.LookupFailed as e:
                return _err(str(e))
        es = requests.entries(wpid=wpid)
        if not es:
            print("no requests")
        for e in es:
            print("%s %-9s %s" % (e["from"]["wpid"][:8], e["state"], requests.describe(e)))
        return 0
    try:
        pkt = _packet(args.target)
    except registry.LookupFailed as e:
        return _err(str(e))
    try:
        if args.op == "send":
            e = requests.send(pkt, args.id, to=args.to, path=args.dir, external=args.external,
                              force=args.force)
            t = e["to"]
            if "external" in t:
                print("Recorded request %s as taken outside wpk. When it is done: "
                      "`wpk request done %s %s -m RESULT`." % (e["id"], pkt.wpid[:8], e["id"]))
            elif t.get("created"):
                d = requests.delegate_state(e) or ("?", 0, None)
                print("Created project %s at %s for request %s; its root %s is %s." % (
                    t["project"], os.path.dirname(os.path.dirname(t["path"])), e["id"],
                    t["wpid"][:8], d[0]))
                if d[0] != "RUNNABLE":
                    print("Not started: %s" % d[2])
            else:
                print("Sent request %s to project %s: its root %s has it as batch %d." % (
                    e["id"], t["project"], t["wpid"][:8], t["batch"]))
            return 0
        if args.op == "cancel":
            e, what = requests.cancel(pkt, args.id, reason=args.reason)
            print("Cancelled request %s of %s; %s." % (e["id"], pkt.wpid[:8], what))
            return 0
        try:
            text = _text_arg(args)
        except OSError as ex:
            return _err(str(ex))
        ok = requests.done(pkt, args.id, text)
        print("Delivered request %s to %s%s." % (args.id, pkt.wpid[:8], "" if ok else
              "; its journal record waits for the running step to end (`wpk request sync`)"))
        return 0
    except requests.RequestError as e:
        return _err(str(e))


def cmd_answer(args) -> int:
    from . import actions, registry
    if _owners_only("answer a packet's questions"):
        return 2
    answers = {}
    for kv in args.answers:
        if "=" not in kv:
            return _err("expected id=answer, got %r" % kv)
        k, v = kv.split("=", 1)
        answers[k.strip()] = v.strip()
    try:
        pkt = _packet(args.target)
    except registry.LookupFailed as e:
        return _err(str(e))
    try:
        note = _text_arg(args)
    except OSError as ex:
        return _err(str(ex))
    return _outcome(actions.answer(pkt, answers, note=note,
                                   take_recommendations=args.take_recommendations,
                                   force=args.force, via="cli", preset=(),
                                   general=args.project_wide))


def cmd_next(args) -> int:
    """The next batch of work (docs/dash-tasks.md §6)."""
    from . import actions, layout, registry
    if _owners_only("give a packet new work"):
        return 2
    from .packet import Packet
    e = registry.get(args.target)
    try:
        pkt = Packet(layout.run_dir(e["path"], e["root"])) if e else _packet(args.target)
    except registry.LookupFailed as ex:
        return _err(str(ex))
    draft = actions.load_draft(pkt) if args.draft else None
    if args.draft and draft is None:
        return _err("no saved draft for %s (the board's Next batch saves one)" % pkt.wpid[:8])
    if args.file == "-":
        text = sys.stdin.read()
    elif args.file:
        try:
            with open(args.file, encoding="utf-8") as fp:
                text = fp.read()
        except OSError as ex:
            return _err(str(ex))
    elif draft:
        text = draft["instruction"]
    else:
        return _err("give the instruction with --file F (- for stdin), or --draft")
    note = args.message if args.message is not None else (draft or {}).get("note")
    archive = args.archive if args.archive is not None else (draft or {}).get("archive_outline")
    carry = args.carry_session or bool((draft or {}).get("carry_session"))
    out = actions.continue_(pkt, text, note=note, archive_outline=archive,
                            carry_session=carry, force=args.force)
    if out.code == 0:
        _poke()
    return _outcome(out)


def _project_dir(target):
    """A registered project name, a project directory, or a packet in one."""
    from . import registry
    from .project import project_of
    e = registry.get(target)
    if e is not None:
        return e["path"]
    if os.path.isfile(os.path.join(target, "project.toml")):
        return os.path.abspath(target)
    try:
        proj = project_of(registry.resolve(target))
    except registry.LookupFailed as ex:
        raise ValueError(str(ex)) from None
    if proj is None:
        raise ValueError("%s is not in a project" % target)
    return proj


def cmd_config(args) -> int:
    """allow / deny / set: change project.toml (long-running.md §6)."""
    from . import executor, project
    try:
        proj = _project_dir(args.target)
        if args.cmd == "allow":
            changes = project.allow(proj, args.tools, executor._who())
        elif args.cmd == "deny":
            changes = project.deny(proj, args.tools, executor._who())
        else:
            pairs = []
            for kv in args.pairs:
                if "=" not in kv:
                    return _err("expected key=value, got %r" % kv)
                k, v = kv.split("=", 1)
                pairs.append((k.strip(), v.strip()))
            changes = project.set_values(proj, pairs, executor._who())
    except (ValueError, project.ProjectError) as e:
        return _err(str(e))
    for c in changes:
        print("wpk: %s" % c, file=sys.stderr)
    if not changes:
        print("wpk: nothing to change", file=sys.stderr)
    return 0


def cmd_migrate(args) -> int:
    import json
    from . import card, migrate
    try:
        res = migrate.migrate(args.targets or None, dry_run=args.dry_run)
    except KeyError as e:
        return _err("not registered: %s" % e.args[0])
    if args.print_card:
        for r in res:
            for path, c in r.get("preview") or []:
                if c.name == args.print_card or r["name"] == args.print_card and \
                        path.endswith(r["name"] + card.SUFFIX):
                    print("# " + path)
                    print(card.render(c))
        return 0
    if args.json:
        for r in res:
            r.pop("preview", None)
        print(json.dumps(res, indent=2))
    else:
        for r in res:
            if r["skipped"]:
                print("%-28s skipped: %s" % (r["name"], r["skipped"]))
                continue
            what = "would write" if args.dry_run else "wrote"
            cs = ", ".join("%s (%d entries, %s)" % (c["name"], c["entries"], c["state"])
                           for c in r["cards"])
            print("%-28s %-10s %s %s" % (r["name"], r["state"], what, cs))
            if not args.dry_run:
                print("%-28s %-10s harvested %d, provisional %d, %s" % (
                    "", "", len(r["harvested"]), len(r["provisional"]),
                    "statistics identical" if not r["problems"] else
                    "%d DIFFERENCES" % len(r["problems"])))
                for p in r["problems"][:10]:
                    print("    " + p)
    return 1 if any(r["problems"] for r in res) else 0


def cmd_card(args) -> int:
    import json
    from . import card, index
    if args.card_cmd == "list":
        rows = index.rows()
        if args.json:
            print(json.dumps(rows, indent=2))
        for r in [] if args.json else rows:
            print("%-36s %-12s %-20s %s" % (r["name"][:36], r["state"], (r["updated"] or "")[:16],
                                           (r["title"] or "")[:70]))
        return 0
    if args.card_cmd == "show":
        try:
            path = index.find(args.target)
        except LookupError as e:
            return _err(str(e))
        c = card.load(path)
        if args.json:
            d = c.to_json()
            d["path"] = path
            print(json.dumps(d, indent=2, ensure_ascii=False))
        else:
            sys.stdout.write(card.render(c))
        return 0
    bad = 0
    for p in args.paths:
        try:
            text = open(p, encoding="utf-8").read()
        except OSError as e:
            bad += 1
            print("%s: %s" % (p, e))
            continue
        c = card.parse(text)
        if args.card_cmd == "fmt":
            card.save(p, c)
            continue
        probs = card.check(c, text)
        for level, msg in probs:
            print("%s: %s: %s" % (p, level, msg))
        bad += any(level == "error" for level, _ in probs)
    return 1 if bad else 0


def cmd_history(args) -> int:
    import json
    from . import history, migrate, registry
    if args.history_cmd == "rebuild":
        n = history.rebuild()
        print("rebuilt %s from %d archives" % (history.db_path(), n))
        return 0
    con = history.connect()
    try:
        if args.history_cmd == "list":
            rows = []
            for pid, name, proj, rs, cs, prov in con.execute(
                    "SELECT id, name, project, run_state, card_state, provisional FROM packet "
                    "ORDER BY project, id"):
                f = history.figures(history.steps(con, packet=pid))
                rows.append(dict(f, id=pid, name=name, project=proj, run_state=rs,
                                 card_state=cs, provisional=bool(prov)))
            if args.json:
                print(json.dumps(rows, indent=2))
            for r in [] if args.json else rows:
                print("%-28s %-10s %-11s %4d steps %9.2f USD%s" % (
                    (r["name"] or r["id"])[:28], r["card_state"], r["run_state"], r["steps"],
                    r["cost_usd"], "  provisional" if r["provisional"] else ""))
            return 0
        es = [e for e in registry.entries() if not args.targets or e["name"] in args.targets]
        bad = 0
        for e in es:
            p = migrate.plan(e)
            if not p["exists"]:
                continue
            if args.history_cmd == "sync":
                for x in p["packets"]:
                    history.sync(e["name"], x["dir"], con=con)
            probs = history.verify_project(con, e["name"], e["path"])
            print("%-28s %s" % (e["name"], "identical" if not probs else
                                "%d differences" % len(probs)))
            for x in probs[:10]:
                print("    " + x)
            bad += bool(probs)
        return 1 if bad else 0
    finally:
        con.close()


def cmd_usage(args) -> int:
    """The token ledger (docs/token-ledger.md): every session's tokens, runner and
    interactive, by source, project, packet, model, client or day."""
    import json
    import time
    from . import clock, cost, ledger, ledger_collect, registry
    home = registry.home()
    if args.action == "collect":
        got = ledger_collect.pass_once(home)
        print("ledger: %(replies)d new replies from %(files)d transcripts, %(packets)d "
              "packets synced, %(console)d console conversations, %(store)d session records" % got)
        return 0
    if args.action == "verify":
        return _usage_verify(home, args.json)
    m = re.match(r"^(\d+)([hd])$", args.since or "1d")
    if not m:
        return _err("--since: expected a duration like 12h or 7d, got %r" % args.since)
    secs = int(m.group(1)) * {"h": 3600, "d": 86400}[m.group(2)]
    since = clock.now().timestamp() - secs
    tables = cost.price_tables(home)
    rows = []
    for t, model, u, rec in ledger.buckets(home, since=since, runner=True):
        rows.append((t, model, u, rec, cost.session_usd(u, cost.model_price(model, tables=tables))))
    acc = {}
    for t, model, u, rec, usd in rows:
        if args.by == "model":
            k = model
        elif args.by == "day":
            k = time.strftime("%Y-%m-%d", time.localtime(t))
        elif args.by == "packet":
            k = "%s/%s" % (rec["project"] or "-", rec["packet_name"] or (rec["wpid"] or "-")[:8])
        else:
            k = rec.get(args.by) or "(none)"
        a = acc.setdefault(k, {"tokens": 0, "work": 0, "usd": 0.0, "unpriced": 0,
                               "sessions": set()})
        a["tokens"] += sum(u.values())
        a["work"] += sum(v for kk, v in u.items() if kk != "cache_read_input_tokens")
        if usd is None:
            a["unpriced"] += sum(u.values())
        else:
            a["usd"] += usd
        a["sessions"].add(rec["session_id"])
    out = sorted(acc.items(), key=lambda kv: -kv[1]["usd"])
    if args.json:
        print(json.dumps([dict(v, key=k, sessions=len(v["sessions"])) for k, v in out], indent=2))
        return 0
    print("%-40s %8s %12s %12s %10s" % (args.by, "sessions", "tokens", "work tokens", "est. $"))
    for k, v in out:
        print("%-40s %8d %12s %12s %10s" % (str(k)[:40], len(v["sessions"]), "{:,}".format(
            v["tokens"]), "{:,}".format(v["work"]), "%.2f%s" % (v["usd"], "*" if v["unpriced"]
                                                              else "")))
    if any(v["unpriced"] for v in acc.values()):
        print("* some tokens have no price ([prices] in config.toml)")
    print("runner sessions are priced from tokens here; a step's own cost is on wpk stats")
    return 0


def _usage_verify(home, as_json):
    import json
    from . import ledger_collect
    steps = ledger_collect.check_steps(home)
    reread = ledger_collect.check_reread(home)
    ok = not steps["less"] and not reread["changed"]
    if as_json:
        print(json.dumps({"ok": ok, "steps": steps, "reread": reread}, indent=2))
        return 0 if ok else 1
    print("runner steps, in groups that share sessions: %(same)d match the ledger, %(more)d "
          "have more in the ledger (sub-agents, later turns), %(none)d had no transcript left "
          "to read, %(less)d have less" % steps)
    for s in steps["less_steps"][:20]:
        print("  less: %s %s step %s session %s: step %d output tokens, ledger %d"
              % (s["project"], s["wpid"][:8], s["step"], s["session"][:8], s["step_output"],
                 s["ledger_output"]))
    print("re-read: %d transcripts read again from the start, %d hourly buckets compared, %d "
          "differ" % (reread["files"], reread["rows"], len(reread["changed"])))
    for c in reread["changed"][:20]:
        print("  differs: session %s %s hour %s: ledger %s, transcripts %s"
              % (c["session"][:8], c["model"], c["hour"], c["ledger"], c["transcripts"]))
    print("ok" if ok else "MISMATCH")
    return 0 if ok else 1


def cmd_stats(args) -> int:
    import json
    from datetime import timedelta
    from . import clock, registry, schema, stats
    es = registry.entries()
    projects = []
    for t in args.targets or [e["name"] for e in es]:
        hit = [e for e in es if e["name"] == t]
        if hit:
            projects.append((t, hit[0]["path"]))
        elif args.history:
            projects.append((t, None))
        elif os.path.isfile(os.path.join(t, "project.toml")):
            projects.append((os.path.basename(os.path.abspath(t)), os.path.abspath(t)))
        else:
            return _err("no registered project or project directory %r" % t)
    since = None
    if args.since:
        m = re.match(r"^(\d+)([smhd])$", args.since)
        if not m:
            return _err("--since: expected a duration like 12h or 7d, got %r" % args.since)
        secs = int(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
        since = schema.format_timestamp(clock.now() - timedelta(seconds=secs))
    if args.history:
        from . import history
        con = history.connect()
        try:
            names = [n for n, _ in projects] if args.targets else history.projects(con)
            steps, finished = history.collect(names, since, con=con)
        finally:
            con.close()
    else:
        steps, finished = stats.collect(projects, since)
    if args.tools:
        from . import toolcost
        attrs = []
        for s in steps:
            a = stats.tool_attrs(s)
            if a:
                a["label"] = stats.ROLLUPS["step"](s)
                attrs.append(a)
        if args.json:
            print(json.dumps({"rows": toolcost.rollup(attrs, args.tools),
                              "repeats": toolcost.repeats(attrs),
                              "top": toolcost.top(attrs)}, indent=2))
        elif not attrs:
            print("No transcripts found.", file=sys.stderr)
        else:
            for line in toolcost.report(attrs, args.tools):
                print(line)
            print("\nBiggest single results:")
            for x in toolcost.top(attrs):
                print("  %9s carried  %-6s %s  (%s)" % (
                    stats._k(x["carried"]), x["tool"], x["target"][:70], x["step"]))
        return 0
    if args.by:
        rows = stats.rollup(steps, args.by)
        if args.json:
            print(json.dumps([dict(f, label=k, steps=n) for k, n, f in rows], indent=2))
        elif not rows:
            print("No steps found.", file=sys.stderr)
        else:
            for line in stats.rollup_report(rows):
                print(line)
        return 0
    gs = stats.groups(steps, finished)
    if args.json:
        print(json.dumps(stats.as_json(gs, args.min), indent=2))
    elif not gs:
        print("No steps found.", file=sys.stderr)
    else:
        for line in stats.report(gs, args.min):
            print(line)
    return 0


def cmd_tick(args) -> int:
    from . import registry, scheduler
    es = registry.entries()
    if args.project:
        es = [e for e in es if e["name"] == args.project]
        if not es:
            return _err("no registered project named %r" % args.project)
    if args.dry_run:
        for d in scheduler.due(es):
            print("%s  %s  %-9s due %s" % (d.project, d.wpid[:8], d.state, d.due))
        return 0
    try:
        jobs = args.jobs or registry.load_config()["max_concurrent"]
    except registry.ConfigError as e:
        return _err(str(e))

    def report(r):
        print("%s %s: %s" % (r.due.project, r.due.wpid[:8], r.msg))
        sys.stdout.flush()
    res = scheduler.tick(es, jobs=jobs, until_idle=args.until_idle, max_steps=args.max_steps,
                         report=report)
    print("%d step%s: %d committed, %d failed, %d skipped" % (
        len(res.ran), "" if len(res.ran) == 1 else "s", res.count(0), res.count(1),
        len(res.ran) - res.count(0) - res.count(1)), file=sys.stderr)
    return 0


def cmd_sched(args) -> int:
    """``wpk sched``: the pool, its queue and its controls (docs/scheduler.md §6.4)."""
    import json
    from . import registry
    from .sched import authz, control, explain
    by = authz.principal_cli()
    op = args.op or "show"
    if op in ("halt", "stop", "resume"):
        mode = {"halt": "drain", "stop": "stop", "resume": "run"}[op]
        return _outcome(control.set_mode(mode, by, args.message))
    if op == "doctor":
        from .sched import doctor
        try:
            checks = doctor.run(probe=not args.no_probe)
        except registry.ConfigError as e:
            return _err(str(e))
        for c in checks:
            print("  %s %s" % (MARK.get(c.level, "?"), c.title))
            if c.detail and c.level != "ok":
                print("      " + c.detail)
            for f in c.fix:
                print("      $ " + f)
        return 1 if any(c.level == "missing" for c in checks) else 0
    if op in ("hold", "release"):
        if not args.project:
            return _err("wpk sched %s needs a project" % op)
        if op == "hold":
            return _outcome(control.hold(args.project, by, args.message))
        return _outcome(control.release(args.project, by))
    try:
        snap = explain.snapshot()
    except registry.ConfigError as e:
        return _err(str(e))
    if op == "jobs":
        if args.json:
            print(json.dumps(snap["jobs"], indent=2))
            return 0
        if not snap["jobs"]:
            print("no jobs")
        for j in snap["jobs"]:
            print("%-12s %-5s %-8s %-10s %s  step %-4s %-5s %s  submitted %s%s" % (
                j["id"], j["kind"], j["state"], j["project"], j["wpid"][:8], j["step"],
                j["size"], j["ref"] or "-", j["submitted"],
                "  cancelling since %s" % j["cancel"] if j["cancel"] else ""))
        return 0
    if args.json:
        print(json.dumps(snap, indent=2))
        return 0
    for line in explain.lines(snap):
        print(line)
    return 0


def cmd_prio(args) -> int:
    from .sched import authz, control
    by = authz.principal_cli()
    if args.next:
        return _outcome(control.run_next(args.target, by))
    if args.clear:
        return _outcome(control.set_prio(args.target, None, by))
    if not args.cls:
        return _err("give a class (urgent, high, normal, low, background), --clear or --next")
    return _outcome(control.set_prio(args.target, args.cls, by))


def cmd_size(args) -> int:
    from .sched import authz, control
    by = authz.principal_cli()
    if args.clear:
        return _outcome(control.set_size(args.target, None, by))
    if not args.size:
        return _err("give a size from [sched.sizes], or --clear")
    return _outcome(control.set_size(args.target, args.size, by))


def cmd_dash(args) -> int:
    try:
        from .dash.server import Board, ServeError
    except ImportError as e:
        return _err("wpk dash needs the dash extra: pip install 'work-packet[dash]' (%s)" % e)
    import asyncio
    import logging
    from . import registry
    logging.basicConfig(format="wpk dash: %(message)s", level=logging.WARNING)
    if os.environ.get("WPK_DEBUG_LOOP"):       # the dispatcher's pass counts (docs/cpu-plan.md P0)
        logging.getLogger("wpk.sched").setLevel(logging.INFO)
    try:
        cfg = registry.load_server_config()
    except registry.ConfigError as e:
        return _err(str(e))
    if args.port is not None:
        cfg["port"] = args.port
    if args.tailnet is not None:
        cfg["tailnet"] = args.tailnet
    if args.run is not None:
        cfg["run"] = args.run
    runner = None
    if cfg["run"]:
        from .dash.runner import Runner, RunnerBusy
        runner = Runner(jobs=args.jobs)
        try:
            runner.acquire()
        except RunnerBusy as e:
            return _err("%s; is another `wpk dash --run` or `wpk serve` up?" % e)

    def ready(board):
        for url in board.urls["network"] + board.urls["loopback"]:
            print("wpk dash: %s (Ctrl-C to stop)" % url, file=sys.stderr)
        if board.gate is not None:
            print("wpk dash: sign in as %s%s; see `wpk url`" % (board.gate.owner, (
                " (read-only: %s)" % ", ".join(cfg["allow"])) if cfg["allow"] else ""),
                file=sys.stderr)
        if runner is not None:
            print("wpk dash: running due packets (one runner for %s)" % runner.home,
                  file=sys.stderr)
        if board.tailnet is not None:
            print("wpk dash: tailnet: only %s; see `wpk url`" % (
                ", ".join(cfg["allow"]) or board.tailnet.owner() or "this node's owner"),
                file=sys.stderr)
    try:
        board = Board(cfg, host=args.host, runner=runner)
        asyncio.run(board.run(ready))
    except ServeError as e:
        return _err(str(e))
    if board.restart is not None:          # in place: same pid (docs/serve-restart-plan.md)
        from .dash import restart
        try:
            restart.exec_self(board.restart["ids"])
        except OSError as e:
            restart.set_status(board.home, board.restart["ids"], "failed",
                               "cannot exec: %s" % e)
            return _err("cannot restart: %s; the VS Code servers are left running for the "
                        "next `wpk serve`" % e)
    return 0


def cmd_desktop(args) -> int:
    """The desktop tab of the IDE server this terminal runs in (docs/desktop.md)."""
    import json
    from . import desktop, registry
    from .dash.ide import KEY, server_dir
    p = os.environ.get("WPK_DESKTOP", "")
    key = p.strip("/").rpartition("/")[2]
    if not KEY.match(key):
        return _err("no desktop here: run this in a terminal of web VS Code opened from the "
                    "board, with [desktop] enabled = true (docs/desktop.md)")
    h = registry.home()
    st = desktop.state(server_dir(h, key)) or {}
    url = None
    try:
        from .dash.server import read_state
        bs = read_state(h)
    except ImportError:
        bs = None
    if bs and bs.get("urls"):
        url = bs["urls"][0].rstrip("/") + desktop.path(key)
    if args.json:
        print(json.dumps({"key": key, "url": url, "path": desktop.path(key),
                          "display": os.environ.get("DISPLAY"), "state": st}, indent=1))
        return 0
    print("desktop  %s" % (url or desktop.path(key) + "  (on the board)"))
    print("display  %s, X %s" % (os.environ.get("DISPLAY", "?"), st.get("x", "?")))
    if st.get("apps"):
        print("windows  %s" % ", ".join(st["apps"]))
    return 0


def cmd_ide(args) -> int:
    import json
    from . import actions, ide, registry, setup
    if not args.look:           # yours until you hand it back (docs/collaboration.md §5.1)
        e = _entry_of(args.target)
        if e is not None:
            out = actions.claim(e)
            print("wpk: %s" % out.msg, file=sys.stderr)
            if out.code:
                return out.code
    try:
        op = ide.resolve(args.target, args.repo, packet=args.packet)
        cfg = ide.load_config()
    except (ide.IdeError, registry.ConfigError) as e:
        return _err(str(e))
    web = None
    if cfg["web"]:
        try:
            from .dash.server import read_state
            st = read_state(registry.home())
        except ImportError:
            st = None
        if st and st.get("urls"):
            # The board serves /ide/<key>/: the target is registered under its key.
            from .dash import ide as dide
            try:
                key = dide.Backends(registry.home(), cfg).register(
                    op.path, None, op.project, op.wpid, None)
                web = st["urls"][0].rstrip("/") + ide.web_path(op, "/ide/%s/" % key)
            except Exception:           # noqa: BLE001  the other links still work
                web = None
    ts = None
    try:
        from .dash.tailscale import Tailnet
        ts = Tailnet()
    except ImportError:
        pass
    links = {"remote": ide.desktop_url(op, ide.ssh_host(cfg, ts)),
             "local": ide.desktop_url(op), "web": web}
    if args.json:
        print(json.dumps(dict(op.to_json(), links=links), indent=1))
    else:
        print("%s: %s" % (op.label, setup.tilde(op.path)))
        if op.note:
            print("  note: " + op.note)
        if op.owner == "runner":
            print("  the runner owns this packet: edits may race a step")
        print("  desktop  %s" % links["remote"])
        print("  here     %s" % links["local"])
        if web:
            print("  web      %s" % web)
    if args.open:
        try:
            argv = ide.launch(op)
        except ide.IdeError as e:
            return _err(str(e))
        print("wpk: opened with %s" % " ".join(argv), file=sys.stderr)
    return 0


def cmd_serve(args) -> int:
    """``wpk serve``: wpkd, the board and the scheduler in one process
    (docs/scheduler.md §7.1). ``--detach`` starts it in the background with its
    log in ``$WPK_HOME/log/wpkd.log``; ``--ensure`` does that only if no wpkd
    holds this home's lease, so cron can run it every few minutes."""
    import subprocess
    import time
    from . import registry
    from .sched import home_lease
    h = registry.home()
    held = home_lease.live(h)
    if args.force and not args.restart:
        return _err("--force goes with --restart")
    if args.stop or args.restart:
        if args.detach or args.ensure or (args.stop and args.restart):
            return _err("--%s does not go with --detach, --ensure or --%s" % (
                ("stop", "restart") if args.stop else ("restart", "stop")))
        if args.restart:
            return _restart_wpkd(h, held, args.force, args.wait)
        return _stop_wpkd(h, held, args.wait)
    if args.ensure and held:
        print("wpk: wpkd is running (host %s, pid %s)" % (held.get("host"), held.get("pid")),
              file=sys.stderr)
        return 0
    if args.detach or args.ensure:
        if held:
            return _err("wpkd is already running for %s: host %s, pid %s" % (
                h, held.get("host"), held.get("pid")))
        logdir = os.path.join(h, "log")
        os.makedirs(logdir, exist_ok=True)
        argv = [sys.executable, "-m", "work_packet", "serve"]
        if args.port is not None:
            argv += ["--port", str(args.port)]
        if args.jobs:
            argv += ["-j", str(args.jobs)]
        with open(os.path.join(logdir, "wpkd.log"), "ab") as log:
            p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                 start_new_session=True)
        deadline = time.time() + 15
        while time.time() < deadline:
            got = home_lease.live(h)
            if got and got.get("pid") == p.pid:
                print("wpk: wpkd started (pid %d); log in %s" % (
                    p.pid, os.path.join(logdir, "wpkd.log")), file=sys.stderr)
                return 0
            if p.poll() is not None:
                return _err("wpkd exited with %s; see %s" % (
                    p.returncode, os.path.join(logdir, "wpkd.log")))
            time.sleep(0.1)
        return _err("wpkd (pid %d) did not take the home's lease; see %s" % (
            p.pid, os.path.join(logdir, "wpkd.log")))
    args.run, args.host, args.tailnet = True, None, None
    return cmd_dash(args)


def _is_wpk(pid):
    from .sched import home_lease
    return home_lease.runs_wpk(pid)


def _wpkd_pid(h, held, flag):
    """``(pid, what)`` of this home's wpkd (or a `wpk dash` board) on this host,
    safe to signal; or ``(None, exit code)`` with the reason printed."""
    import socket
    from .dash.server import read_state
    what = "wpkd"
    if held is None:                       # no wpkd: maybe a `wpk dash` board
        st = read_state(h)
        if not st:
            return None, _err("wpkd is not running for %s" % h)
        held, what = {"host": st.get("host") or socket.gethostname(), "pid": st["pid"]}, "the board"
    pid = int(held["pid"])
    if held.get("host") != socket.gethostname():
        return None, _err("%s for %s runs on host %s (pid %d); run `wpk serve %s` there"
                          % (what, h, held.get("host"), pid, flag))
    if not _is_wpk(pid):
        return None, _err("pid %d (in %s's lease) is not wpk; not signalling it" % (pid, what))
    return pid, what


def _restart_wpkd(h, held, force, wait_s):
    """``wpk serve --restart``: a request file and SIGUSR2; the board waits for
    running steps (not with ``force``), then execs itself with the same pid and
    adopts its VS Code servers (docs/serve-restart-plan.md). Reports how it went."""
    import signal
    import time
    from .dash import restart
    from .sched import authz
    pid, what = _wpkd_pid(h, held, "--restart")
    if pid is None:
        return what
    try:
        rid = restart.request(h, force, authz.principal_cli())
    except OSError as e:
        return _err("cannot write the restart request: %s" % e)
    try:
        os.kill(pid, signal.SIGUSR2)
    except ProcessLookupError:
        return _err("%s (pid %d) had already exited" % (what, pid))
    except PermissionError as e:
        return _err("cannot signal %s (pid %d): %s" % (what, pid, e))
    print("wpk: restarting %s (pid %d)%s" % (what, pid, " now" if force else ""),
          file=sys.stderr)
    log = os.path.join(h, "log", "wpkd.log")
    deadline, said = time.time() + wait_s, None
    while time.time() < deadline:
        st = restart.status(h, rid)
        if st is not None:
            if st["state"] == "done":
                print("wpk: %s restarted (pid %d)" % (what, pid), file=sys.stderr)
                return 0
            if st["state"] == "failed":
                return _err("%s did not restart: %s" % (what, st.get("msg")))
            if st["state"] == "waiting" and st.get("msg") != said:
                said = st.get("msg")
                if not said.startswith("0 "):
                    print("wpk: waiting for %s (--restart --force to restart now)" % said,
                          file=sys.stderr)
        if not _is_wpk(pid):
            return _err("%s (pid %d) exited while restarting; see %s" % (what, pid, log))
        time.sleep(0.2)
    if said and not said.startswith("0 "):
        print("wpk: %s is still waiting for its running steps; it restarts when they are "
              "done. `wpk serve --restart --force` restarts it now" % what, file=sys.stderr)
        return 0
    return _err("%s (pid %d) has not restarted after %g s; see %s" % (what, pid, wait_s, log))


def _stop_wpkd(h, held, wait_s):
    """``wpk serve --stop``: SIGTERM to this home's wpkd (what systemd sends), then
    wait for it to let go of the lease. Running steps are waited for (§4), so a
    wpkd with steps out may take longer than ``wait_s``; it is left to finish."""
    import signal
    import time
    pid, what = _wpkd_pid(h, held, "--stop")
    if pid is None:
        return what
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        print("wpk: %s (pid %d) had already exited" % (what, pid), file=sys.stderr)
        return 0
    except PermissionError as e:
        return _err("cannot signal %s (pid %d): %s" % (what, pid, e))
    print("wpk: stopping %s (pid %d)" % (what, pid), file=sys.stderr)

    def gone():
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        from . import procs
        return procs.zombie(pid)
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if gone():
            print("wpk: %s stopped" % what, file=sys.stderr)
            return 0
        time.sleep(0.2)
    print("wpk: %s (pid %d) is still finishing its running steps; it exits when they are "
          "done. `wpk sched stop` kills them; see %s" % (
              what, pid, os.path.join(h, "log", "wpkd.log")), file=sys.stderr)
    return 0


def cmd_url(args) -> int:
    try:
        from .dash.server import read_state
        from . import registry
    except ImportError as e:
        return _err("wpk url needs the dash extra: pip install 'work-packet[dash]' (%s)" % e)
    st = read_state(registry.home())
    if st is None:
        return _err("the board is not running (start it with `wpk dash` or `wpk serve`)")
    if st.get("sock"):
        from .dash.server import ssh_line
        print("# on your laptop, then open http://localhost:%d/" % st.get("port", 7878))
        print(ssh_line(registry.home(), st.get("port", 7878)))
    for url in st.get("urls", []):
        if not st.get("sock") or not url.startswith("http://localhost"):
            print(url)
    if st.get("auth") == "unix":
        from .dash import login
        cfg = registry.load_server_config()
        print("# sign in: open the URL, then run the `wpk login CODE` it shows "
              "(in any shell here)")
        if cfg["allow"]:
            print("# read-only for: %s" % ", ".join(cfg["allow"]))
            stop = login.reachable_by_others(registry.home())
            if stop:
                print("# but they cannot reach %s: chmod o+x %s (and each directory above)"
                      % (login.drop_dir(registry.home()), stop))
    return 0


def cmd_login(args) -> int:
    """``wpk login CODE``: prove to a board (yours, or ``--home``'s) that you
    are the Unix user running this (docs/unix-login.md)."""
    import getpass
    from . import registry
    from .dash import login
    home = os.path.abspath(os.path.expanduser(args.home)) if args.home else registry.home()
    try:
        path = login.drop(home, args.code)
    except ValueError as e:
        return _err(str(e))
    except FileExistsError:
        return _err("that code was already used")
    except FileNotFoundError:
        return _err("no board takes sign-ins at %s (no login/ there); is it the right "
                    "--home?" % home)
    except PermissionError:
        return _err("cannot write to %s: is %s's board shared with you "
                    "([server] allow)?" % (login.drop_dir(home), home))
    print("wpk: signed in as %s; the browser carries on by itself (%s)"
          % (getpass.getuser(), path), file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="wpk", description="work-packet")
    parser.add_argument("--version", action="version", version=f"wpk {__version__}")
    sub = parser.add_subparsers(dest="cmd", metavar="<command>")

    p = sub.add_parser("check", help="validate packets against the format spec",
                       description="Check a packet, a project or a runner home against "
                       "docs/spec.md. With no path, check the runner home and every "
                       "registered project.")
    p.add_argument("path", nargs="?", help="packet, project or runner home directory")
    p.add_argument("--strict", action="store_true", help="fail on warnings too")
    p.add_argument("-q", "--quiet", action="store_true", help="print errors only")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("new", help="create and register a project",
                       description="Create a project with the blank template: the prompt "
                       "becomes the root packet's first instruction. Without a prompt the "
                       "root is PAUSED for setup, with no instruction yet.")
    p.add_argument("name")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--prompt", help="the task, as text (without one, the root is held "
                   "for setup: see `wpk setup` and `wpk doctor`)")
    g.add_argument("--prompt-file", help="the task, from a file")
    p.add_argument("--from-setup", metavar="PROJECT",
                   help="copy [setup] (with the clones in its work/ and the links in its "
                   "identity/), [permissions] and "
                   "limits from another project; `wpk setup NAME --apply` then clones")
    p.add_argument("--dir", help="project directory (default ./<name>); with --packet, "
                   "the packet folder")
    p.add_argument("--here", action="store_true",
                   help="make the current directory (a clone, or any folder) the packet: "
                   "the card and .wpk/ go in it, and steps work in it")
    p.add_argument("--packet", action="store_true",
                   help="the packet layout in --dir or ./<name>, as --here does")
    p.add_argument("--model", help="model for the root packet")
    p.add_argument("--tz", help="IANA zone for resume times (default: local)")
    p.add_argument("--paused", action="store_true", help="create the root PAUSED")
    p.add_argument("--dry-run", action="store_true", help="print what would be created")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("start", help="make a packet with a starter: a folder, a repo, an issue",
                       description="docs/starters-v1.md. `wpk start` lists the starters and "
                       "their fields. `wpk start issue issue=home:owner/repo#12` makes a "
                       "packet from an issue; held for setup unless --go.")
    p.add_argument("starter", nargs="?")
    p.add_argument("values", nargs="*", metavar="KEY=VALUE")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--recipe", metavar="FILE", help="a recipe as JSON (- for stdin)")
    g.add_argument("--recipes", metavar="FILE",
                   help="several packets at once (docs/agent-dispatch.md §5.1): a JSON list "
                   "of {\"starter\": ..., field values} or recipes (- for stdin); all are "
                   "checked first, and one refusal makes none")
    p.add_argument("--search", metavar="FIELD", help="list the choices for a field "
                   "(its value is the search text)")
    p.add_argument("--go", action="store_true", help="runnable at once (needs an objective); "
                   "wpkd starts it now")
    p.add_argument("--open", choices=("ide-web", "ide-desktop"),
                   help="yours to work on in VS Code: the objective waits as the first "
                   "session's kickoff, and the result has a link that opens it")
    p.add_argument("--keep-on-fail", action="store_true",
                   help="if the repo clones but its dependencies fail, keep it as a held "
                   "packet to fix by hand, instead of removing it")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--parent", metavar="PACKET", help="make them sub-packets of this packet "
                   "(default: the packet this session is in; docs/sub-packets.md §2)")
    g.add_argument("--sibling", action="store_true",
                   help="made from a packet, but not its sub-packets")
    p.add_argument("--dry-run", action="store_true", help="say what it would do")
    p.add_argument("--json", action="store_true",
                   help="machine-readable: with --dry-run the recipes and what they would do; "
                   "else what was made (name, wpid, folder, branch, board, url, open_url)")
    p.add_argument("--list", action="store_true", help="the starters and their fields")
    p.set_defaults(func=cmd_start)

    p = sub.add_parser("convert", help="move a v0.2 project into the packet layout",
                       description="Renames only: the project becomes <packet>/.wpk/, "
                       "packets/ becomes runs/, the card goes to the packet folder. A tarball "
                       "is written first. Projects with repos are not converted yet.")
    p.add_argument("name")
    p.add_argument("--dry-run", action="store_true", help="print what would move")
    p.set_defaults(func=cmd_convert)

    p = sub.add_parser("adopt", help="register an existing project directory")
    p.add_argument("dir")
    p.set_defaults(func=cmd_adopt)

    p = sub.add_parser("rm", help="take a project off the board, keeping its history "
                       "(files are kept)")
    p.add_argument("name")
    p.add_argument("--forget", action="store_true",
                   help="only remove the registry entry: no history is kept")
    p.set_defaults(func=cmd_rm)

    p = sub.add_parser("close", help="take a packet off the board (it stays in history); "
                       "--delete removes its folder too",
                       description="Refuses while something is busy in it, and --delete "
                       "refuses to lose uncommitted or untracked work (commits on no remote "
                       "are bundled into history) or a folder wpk did not make. "
                       "`wpk outstanding` shows what is in the way "
                       "(docs/close-remove-plan.md).")
    p.add_argument("target", nargs="?", help="project name, WPID or directory; default "
                   "$WPK_WPID or the current directory")
    p.add_argument("--delete", action="store_true", help="delete the packet's folder too")
    p.add_argument("--stop", action="store_true",
                   help="cancel its queued work and end stranded VS Code servers first")
    p.add_argument("--drop", action="store_true", help="mark an open packet dropped, not done")
    p.add_argument("--with-children", action="store_true",
                   help="close the open packets made from it first (each checked the same way)")
    p.add_argument("--force", action="store_true",
                   help="with --delete: delete even what is not committed")
    p.add_argument("-m", "--message", help="a closing note, kept in the journal")
    p.set_defaults(func=cmd_close)

    p = sub.add_parser("closed", help="the closed packets: list them, reopen, forget, or "
                       "delete a kept folder")
    p.add_argument("op", nargs="?", choices=("reopen", "forget", "delete"))
    p.add_argument("id", nargs="?", help="an id from `wpk closed`, or a name (the newest)")
    p.add_argument("--force", action="store_true",
                   help="delete: even what is not committed")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_closed)

    p = sub.add_parser("outstanding", help="what is outstanding in a packet: live work, "
                       "uncommitted files, commits on no remote",
                       description="Changes nothing. Exit 0: clean; 1: notes only; 2: "
                       "something busy or unsaved (docs/close-remove-plan.md).")
    p.add_argument("target", nargs="?", help="project name, WPID or directory; default "
                   "$WPK_WPID or the current directory")
    p.add_argument("--board", help="every packet on this board, one line each")
    p.add_argument("--all", action="store_true", help="every registered packet, one line each")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_outstanding)

    p = sub.add_parser("board", help="list, make or delete the dash's boards, or move a "
                       "project to one", description="With no operation, list the boards "
                       "and their projects. Deleting a board moves its projects to main.")
    bsub = p.add_subparsers(dest="op", metavar="<op>")
    bp = bsub.add_parser("list", help="each board and its projects")
    bp = bsub.add_parser("new", help="make a board")
    bp.add_argument("name")
    bp.add_argument("--title", help="a longer name, shown on the board")
    bp = bsub.add_parser("rm", help="delete a board; its projects move to main")
    bp.add_argument("name")
    bp = bsub.add_parser("move", help="put a project on a board")
    bp.add_argument("name", help="the project")
    bp.add_argument("board")
    bp = bsub.add_parser("set", help="set a board's title or dir (where its new packets go; "
                         "empty to unset)")
    bp.add_argument("name")
    bp.add_argument("pairs", nargs="+", metavar="KEY=VALUE")
    bp = bsub.add_parser("show", help="a board's settings, notes file and packet directory")
    bp.add_argument("name")
    p.set_defaults(func=cmd_board)

    p = sub.add_parser("repos", help="the repos an agent may name ([[repo]] in config.toml "
                       "and the board's .toml)", description="docs/agent-dispatch.md §4. "
                       "`wpk start clone clone=@NAME` clones one.")
    p.add_argument("--board", help="with this board's own (they win by name)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_repos)

    p = sub.add_parser("template", help="task templates: list, show, check",
                       description="docs/prompt-intake.md §4. A template is <name>.wpt.md "
                       "(YAML spec, Jinja2 prompt) in $WPK_HOME/templates or "
                       "$WPK_HOME/boards/<board>/templates (the board's win by name).")
    tsub = p.add_subparsers(dest="op", metavar="<op>")
    tp = tsub.add_parser("list", help="the templates offered on a board")
    tp.add_argument("--board", help="the board (default: this packet's, else main)")
    tp.add_argument("--json", action="store_true")
    tp = tsub.add_parser("show", help="a template: its parameters and prompt")
    tp.add_argument("name")
    tp.add_argument("--board", help="the board (default: this packet's, else main)")
    tp.add_argument("--json", action="store_true")
    tp = tsub.add_parser("check", help="check template files (default: all of them)")
    tp.add_argument("paths", nargs="*", metavar="FILE")
    p.set_defaults(func=cmd_template, json=False)

    p = sub.add_parser("context", help="what an agent making packets should know: your notes, "
                       "the board's notes, the repos, where packets go",
                       description="docs/agent-dispatch.md §4.2. Notes: $WPK_HOME/agent.md "
                       "and $WPK_HOME/boards/<board>.md.")
    p.add_argument("--board", help="the board (default: this packet's, else main)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_context)

    p = sub.add_parser("guard", help="the push guard: keep agents from pushing to branches "
                       "with an open pull request",
                       description="docs/sub-packets.md §5. The repos are in guard.toml in "
                       "wpk's home. install and remove set up this host's git and Claude Code "
                       "hooks; allow lets one agent push of a branch through (yours only).")
    p.add_argument("op", choices=("status", "install", "remove", "allow"), nargs="?",
                   default="status")
    p.add_argument("branch", nargs="?", help="with allow: the branch (default: the one "
                   "checked out here)")
    p.add_argument("--pr", action="store_true",
                   help="with allow: one pull request action instead of a push")
    p.set_defaults(func=cmd_guard)

    p = sub.add_parser("deliver", help="a packet's delivery on completion: show it, push now, "
                       "or cancel it", description="docs/agent-dispatch.md §5.4. A packet "
                       "with [deliver] pushes its branch (or opens its PR) when it completes.")
    p.add_argument("target", help="project name")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--now", action="store_true", help="deliver now, whatever its state")
    g.add_argument("--off", action="store_true", help="cancel delivery")
    g.add_argument("--set", choices=("push", "draft-pr", "pr"),
                   help="turn delivery on (with --gate)")
    p.add_argument("--gate", help="with --set: a command that must pass first")
    p.set_defaults(func=cmd_deliver)

    p = sub.add_parser("kickoff", help="start the packet's first session with its kickoff "
                       "(what `wpk start --open` left for it)",
                       description="docs/agent-dispatch.md §6.2. Takes the kickoff, once: run "
                       "again, it only shows the packet.")
    p.add_argument("target", nargs="?", default=None,
                   help="WPID or project (default: this packet, $WPK_WPID or .)")
    p.add_argument("--print", action="store_true", help="print it instead of starting a session")
    p.set_defaults(func=cmd_kickoff)

    p = sub.add_parser("watch", help="the boards' watchers: list them, or poll them now",
                       description="Watchers are [[watch]] tables in boards/<board>.toml; "
                       "the board's runner polls them (docs/starters-v1.md).")
    wsub = p.add_subparsers(dest="op", metavar="<op>")
    wsub.add_parser("list", help="each watcher, when it last polled, what it made")
    wp = wsub.add_parser("poll", help="poll now (all, a board's, or board/name)")
    wp.add_argument("which", nargs="?", help="board or board/name")
    wp.add_argument("--dry-run", action="store_true", help="say what it would make")
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("seen", help="finished projects not looked at yet; mark them seen",
                       description="With no project: list the projects whose run stopped "
                       "(DONE, or STOPPED by a limit) since anyone looked. With projects, or "
                       "--all: mark them seen, as opening them on the board does "
                       "(docs/overview-recent.md).")
    p.add_argument("projects", nargs="*")
    p.add_argument("--all", action="store_true", help="mark every one listed seen")
    p.set_defaults(func=cmd_seen)

    p = sub.add_parser("docs", help="the project's Sphinx docs: list, build, open",
                       description="Find Sphinx docs in the project's work, say whether "
                       "their newest build is stale, and build them (into the runner home, "
                       "not the work) or open them (docs/sphinx-docs-v1.md).")
    p.add_argument("project", nargs="?", help="a project name or directory (default: here)")
    p.add_argument("--build", action="store_true", help="build the stale ones now")
    p.add_argument("--force", action="store_true", help="with --build: build even if fresh")
    p.add_argument("--open", action="store_true", help="open the built docs in a browser")
    p.set_defaults(func=cmd_docs)

    p = sub.add_parser("pr", help="hand a packet back to its forge: push, open a pull request",
                       description="Push the packet's branch and open a pull request into "
                       "its repo's default branch, from the packet's report; for an issue, "
                       "one that closes it. Again: pushes, and finds the same one "
                       "(docs/starters-v1.md, Hand-off).")
    p.add_argument("project")
    p.add_argument("--draft", action="store_true", help="open it as a draft")
    p.add_argument("--dry-run", action="store_true", help="say what it would do")
    p.set_defaults(func=cmd_pr)

    p = sub.add_parser("ps", help="list packets of registered projects",
                       description="Each packet with whose move it is (BALL, who:why; "
                       "docs/collaboration.md §4.1). Projects marked done are left out.")
    p.add_argument("--all", action="store_true", help="include projects that are done")
    p.add_argument("--raw", action="store_true", help="the executor's state instead of the ball")
    p.add_argument("--project", help="only this project")
    p.set_defaults(func=cmd_ps)

    p = sub.add_parser("stats", help="step statistics per harness, model and profile, "
                                     "with advice")
    p.add_argument("targets", nargs="*", help="project names or directories (default: all)")
    p.add_argument("--since", help="only steps that ended in this long, e.g. 7d or 12h")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--min", type=int, default=30, help="steps a group needs for advice")
    p.add_argument("--by", choices=("project", "packet", "item", "model", "route", "basis",
                                    "worker", "day", "step"),
                   help="instead, a table of token use and cost per project, packet, "
                        "plan item (the memento's item), model, route (account@host), "
                        "cost basis (harness, priced, plugin), worker (agent, studio), "
                        "day or step")
    p.add_argument("--tools", nargs="?", const="tool", choices=("tool", "kind", "target"),
                   help="instead, what used up context inside steps: by tool (default), "
                        "by kind (a shell command's program) or by target (file or command)")
    p.add_argument("--history", action="store_true",
                   help="read the history store instead of the runs")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("usage", help="every session's tokens and est. cost from the token "
                                     "ledger: runner, your sessions and wpk's own calls")
    p.add_argument("action", nargs="?", choices=("show", "collect", "verify"), default="show",
                   help="show (default), collect (one ledger pass now) or verify (check the "
                   "ledger against runner steps, and that re-reading every transcript changes "
                   "nothing)")
    p.add_argument("--since", help="this long back, e.g. 12h or 7d (default 1d)")
    p.add_argument("--by", default="source",
                   choices=("source", "project", "packet", "model", "client", "day", "board",
                            "attribution"),
                   help="group by (default source)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_usage)

    p = sub.add_parser("migrate", help="write cards for registered v0.2 projects, link their "
                       "runs and copy their records and metrics into the history store "
                       "(docs/migration-v1.md); nothing is moved or deleted")
    p.add_argument("targets", nargs="*", help="project names (default: all)")
    p.add_argument("--dry-run", action="store_true", help="print what it would do")
    p.add_argument("--print", dest="print_card", metavar="NAME",
                   help="with --dry-run: print the card it would write for NAME")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_migrate)

    p = sub.add_parser("card", help="packet cards (<name>.wp.md): list, show, check, fmt")
    csub = p.add_subparsers(dest="card_cmd", required=True)
    q = csub.add_parser("list", help="the cards in the index, newest first")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_card)
    q = csub.add_parser("show", help="print a card, or its JSON form")
    q.add_argument("target", nargs="?", default=".", help="name, id, path or directory")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_card)
    q = csub.add_parser("check", help="check cards strictly")
    q.add_argument("paths", nargs="+")
    q.set_defaults(func=cmd_card)
    q = csub.add_parser("fmt", help="rewrite cards in canonical form")
    q.add_argument("paths", nargs="+")
    q.set_defaults(func=cmd_card)

    p = sub.add_parser("history", help="the history store: list, verify, sync, rebuild")
    hsub = p.add_subparsers(dest="history_cmd", required=True)
    q = hsub.add_parser("list", help="packets in the history store, with totals")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_history)
    q = hsub.add_parser("verify", help="compare every statistic of registered projects "
                        "between their runs and the history store")
    q.add_argument("targets", nargs="*")
    q.set_defaults(func=cmd_history)
    q = hsub.add_parser("sync", help="load active runs' metrics (provisional)")
    q.add_argument("targets", nargs="*")
    q.set_defaults(func=cmd_history)
    q = hsub.add_parser("rebuild", help="make the database again from the archives")
    q.set_defaults(func=cmd_history)

    p = sub.add_parser("show", help="print a packet's status, memento and children")
    p.add_argument("target", help="WPID (or unique prefix), project name or directory")
    p.add_argument("--dispatched", action="store_true",
                   help="its sub-packets, with their states")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("report", help="print a finished packet's completion report: outcome, "
                       "decisions, deliverables and open items, with its children's")
    p.add_argument("target", help="WPID (or unique prefix), project name or directory")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("log", help="print a packet's journal, or one step")
    p.add_argument("target", help="WPID (or unique prefix), project name or directory")
    p.add_argument("--step", type=int, help="show this step's summary, diff and meta")
    p.set_defaults(func=cmd_log)

    for op, h in (("pause", "set PAUSED"),
                  ("resume", "set NEEDS_INPUT, PAUSED or FAILED back to RUNNABLE")):
        p = sub.add_parser(op, help=h + " (a WPID, or every packet of a project)")
        p.add_argument("target", help="WPID (or unique prefix), project name or directory")
        if op == "resume":
            p.add_argument("--force", action="store_true",
                           help="resume a root held for setup even if doctor finds "
                                "something missing")
        p.set_defaults(func=cmd_admin, force=False)

    for op, h in (("done", "mark a project done: it leaves the active views"),
                  ("drop", "drop a project: done, without finishing it"),
                  ("reopen", "open a project marked done or dropped again")):
        p = sub.add_parser(op, help=h, description=h + " (docs/collaboration.md §4.1). "
                           "A runner that has it (RUNNABLE or SLEEPING) leaves it.")
        p.add_argument("target", nargs="?", help="project name, WPID (or unique prefix) or "
                       "directory; default $WPK_WPID")
        if op != "reopen":
            p.add_argument("-m", "--message", help="a closing note, kept in the journal")
        p.set_defaults(func=cmd_mark)

    p = sub.add_parser("plan", help="your planning fields for a project: priority, due, ...",
                       description="Priority (now, next, later, someday), rank, due date "
                       "and kind, estimate, what it is blocked by, and an area tag, kept in "
                       "the project's card (docs/collaboration.md §9.2). With no change, "
                       "prints them. \"\" unsets a field.")
    p.add_argument("target", nargs="?", help="project name, WPID or directory; default the "
                   "packet you are in")
    p.add_argument("--priority", choices=("now", "next", "later", "someday", ""))
    p.add_argument("--rank")
    p.add_argument("--due", help="YYYY-MM-DD")
    p.add_argument("--due-kind", dest="due_kind", choices=("hard", "soft", ""))
    p.add_argument("--estimate", help="like 4h, 2d, 1w")
    p.add_argument("--blocked-by", dest="blocked_by", help="comma-separated")
    p.add_argument("--area")
    p.add_argument("--milestone", help="a milestone of its board; its date is a soft due")
    p.add_argument("--force", action="store_true", help="put it in now even if now is full")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("todo", help="capture a line into the board's Inbox",
                       description="A thing to do, kept on the board until you make it a "
                       "packet or drop it (docs/collaboration.md §9.6).")
    p.add_argument("text", nargs="*")
    p.add_argument("--board", help="the board it belongs to")
    p.add_argument("--list", action="store_true", help="list what is captured")
    p.add_argument("--drop", metavar="ID", help="drop an item")
    p.set_defaults(func=cmd_todo)

    p = sub.add_parser("job", help="a long command that outlives the step; the packet sleeps on it",
                       description="The command runs on whatever the project uses (this machine, "
                       "SLURM or LSF). End the step with `resume: wait job <name>` (docs/long-jobs.md).")
    jsub = p.add_subparsers(dest="op", metavar="<op>", required=True)
    j = jsub.add_parser("submit", help="start a command: wpk job submit --time 6h -- make regress")
    j.add_argument("--time", help="stop it after this long: 90m, 6h (required)")
    j.add_argument("--name", help="what to wait for it by (default: the command's name)")
    j.add_argument("--size", help="a size from config.toml")
    j.add_argument("--cpus", type=int, help="cores, instead of the size's")
    j.add_argument("--mem", help="memory, such as 8G, instead of the size's")
    j.add_argument("--wait", type=float, default=45, metavar="S",
                   help="wait up to S seconds to see it submitted (default 45)")
    j.add_argument("--packet", help="the packet (default: the one you are in)")
    j.add_argument("command", nargs=argparse.REMAINDER, help="-- then the command")
    for op, text in (("ls", "the packet's jobs"), ("status", "how one is doing"),
                     ("log", "the end of its output"), ("cancel", "stop it")):
        j = jsub.add_parser(op, help=text)
        if op != "ls":
            j.add_argument("name", help="its name or id")
        if op == "log":
            j.add_argument("-n", "--lines", type=int, default=40)
        j.add_argument("--packet", help="the packet (default: the one you are in)")
    j = jsub.add_parser("signal", help="from inside a job: tell the waiting packet something now")
    j.add_argument("text")
    j = jsub.add_parser("exec")             # what the batch system runs
    j.add_argument("dir")
    p.set_defaults(func=cmd_job)

    p = sub.add_parser("schedule", help="run a command or a step every so often",
                       description="A schedule belongs to the project; no step has to renew it "
                       "(docs/schedules.md). With no operation: list them.")
    p.add_argument("--packet", help="the project (default: the one you are in)")
    p.set_defaults(func=cmd_schedule, op=None)
    ssub = p.add_subparsers(dest="op", metavar="<op>")
    s = ssub.add_parser("add", help='wpk schedule add collect --every "monday 05:41" -- python3 collect.py',
                        description="Runs a command (after --) or gives the packet a new task (--step).")
    s.add_argument("name")
    s.add_argument("--every", required=True, metavar="WHEN",
                   help="'monday 05:41', 'mon,thu 05:41', 'daily 07:00', 'weekday 08:30', 'month', "
                   "'month 15 09:00', '4h', '2 days'; in the project's time zone")
    s.add_argument("--step", metavar="TEXT", help="a new task for the packet, instead of a command")
    s.add_argument("--output", action="append", metavar="GLOB",
                   help="files it writes: a new or changed one is news (may be repeated)")
    s.add_argument("--notify", choices=("quiet", "board", "push"),
                   help="new output: quiet (only on its page), board (the default) or push")
    s.add_argument("--time", help="stop the command after this long (default 1h)")
    s.add_argument("--size", help="the command's job size; a size can name a host")
    s.add_argument("--cwd", help="where it runs, from the project's folder (default: there)")
    s.add_argument("--replace", action="store_true", help="change the schedule of that name")
    for op, text in (("list", "the project's schedules"), ("show", "one, and its runs"),
                     ("run", "run it now"), ("pause", "stop it for a while"),
                     ("resume", "go on; what was missed is not caught up"),
                     ("rm", "remove it; the record of its runs stays")):
        q = ssub.add_parser(op, help=text)
        if op != "list":
            q.add_argument("name")
        if op == "show":
            q.add_argument("-n", "--lines", type=int, default=10, help="how many runs")
    for q in ssub.choices.values():     # after the operation too
        q.add_argument("--packet", default=argparse.SUPPRESS,
                       help="the project (default: the one you are in)")

    p = sub.add_parser("run", help="run a command as a job of the packet you are in",
                       description="Runs the command as usual (its output here, its exit "
                       "status yours) and, in a packet folder, records it as a job: the "
                       "board shows it waiting on the command, and a failure needs you "
                       "(docs/collaboration.md W7). The board's Run a command does the same.")
    p.add_argument("command", nargs=argparse.REMAINDER, help="-- then the command")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("statusline", help="one line about the packet you are in, for "
                       "Claude Code's statusLine",
                       description="Reads Claude Code's status line JSON on stdin (its cwd) "
                       "and prints whose move it is and what waits on you. The board's "
                       "hooks switch sets it in a packet folder that has no status line of "
                       "its own (docs/collaboration.md §7.10).")
    p.set_defaults(func=cmd_statusline)

    p = sub.add_parser("brief", help="today's focus brief: overnight, what needs you, "
                       "where to focus and why",
                       description="Built each weekday morning by the board ([focus] time, "
                       "default 08:30): a model writes it from the board, your sessions and "
                       "your repos ([focus] agent, model), with the scored brief as the "
                       "fallback (docs/focus-brief-review.md). Prints today's, building it "
                       "if needed.")
    p.add_argument("--rebuild", action="store_true", help="build it again now")
    p.add_argument("--no-agent", action="store_true",
                   help="with --rebuild: the scored brief only, no model call")
    p.add_argument("--day", help="an earlier day's, YYYY-MM-DD")
    p.set_defaults(func=cmd_brief)

    p = sub.add_parser("shutdown", help="the end of the day: checkpoint, load the night "
                       "shift, pick tomorrow's first")
    p.set_defaults(func=cmd_shutdown)

    p = sub.add_parser("hooks", help="the Claude Code hooks that tell the board about "
                       "sessions in a packet folder",
                       description="install, remove or show wpk's hooks in the folder's "
                       ".claude/settings.local.json (your own hooks there are kept). They "
                       "record when Claude works, waits or asks permission, never what was "
                       "said (docs/collaboration.md §4.3).")
    p.add_argument("op", choices=("install", "remove", "status"))
    p.add_argument("target", nargs="?", help="project name, WPID or directory; default the "
                   "packet you are in")
    p.set_defaults(func=cmd_hooks)

    p = sub.add_parser("autonomy", help="how much the runner may do on its own",
                       description="manual: the runner runs only what you hand it. handoff: "
                       "it works a hand-off until it stops. runner: it may also act on "
                       "schedules and children; --review says when you look (each task, "
                       "on failure only, or never: then finishing means done). "
                       "docs/collaboration.md §4.4.")
    p.add_argument("mode", choices=("manual", "handoff", "runner"))
    p.add_argument("target", nargs="?", help="project name, WPID (or unique prefix) or "
                   "directory; default $WPK_WPID")
    p.add_argument("--review", choices=("each", "failure", "never"))
    p.set_defaults(func=cmd_mark)

    p = sub.add_parser("take", help="take a packet for yourself (the studio): the runner "
                       "leaves it alone until you release it",
                       description="An idle packet is PAUSED (reason studio) now; a running "
                       "one after its step. NEEDS_INPUT, COMPLETED and FAILED packets keep "
                       "their state. status.md names you in taken_by.")
    p.add_argument("target", help="WPID (or unique prefix)")
    p.set_defaults(func=cmd_take)

    p = sub.add_parser("release", help="hand a taken packet back",
                       description="A packet the take paused goes back to the runner, or "
                       "with --hold stays PAUSED (reason held).")
    p.add_argument("target", help="WPID (or unique prefix)")
    p.add_argument("--hold", action="store_true", help="leave it PAUSED, reason held")
    p.add_argument("--force", action="store_true", help="release someone else's take")
    p.set_defaults(func=cmd_take)

    p = sub.add_parser("checkpoint", help="record where a packet stands after work by hand",
                       description="A status line (and a body, and the next action) as the "
                       "packet's next step, so the board shows where it stands. --next also "
                       "becomes the instruction the next autonomous step starts from. "
                       "Sessions VS Code opened for a packet run it through /wpk-checkpoint.")
    p.add_argument("target", nargs="?", help="WPID (or unique prefix); default $WPK_WPID")
    p.add_argument("-m", "--message", required=True, help="the status line: where it stands")
    p.add_argument("--body", help="a file with the rest of the summary (- for stdin)")
    p.add_argument("--next", help="the next action, one line")
    p.add_argument("--tick", action="append", metavar="ITEM",
                   help="mark this state/outline.md item done (repeatable)")
    p.add_argument("--worker", choices=("session", "studio", "scribe"), default="session",
                   help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_checkpoint)

    p = sub.add_parser("studio", help="open, close or show a packet's studio; its kernel",
                       description="The studio (docs/interaction.md §6b): open takes the "
                       "packet and starts a session (work in it on the board); close "
                       "records the session as one step and releases the packet. "
                       "exec, query and datasets use the studio's kernel (Python and "
                       "DuckDB in the studio's folder); run them in that folder.")
    p.add_argument("op", choices=("open", "close", "status", "exec", "query", "datasets",
                                  "look"))
    p.add_argument("target", nargs="*",
                   help="open/close/status: WPID (or unique prefix); exec: Python code; "
                   "query: SQL; look: the file to see")
    p.add_argument("-f", "--file", help="exec: run this Python file")
    p.add_argument("--limit", type=int, default=50, help="query: rows to show (default 50)")
    p.add_argument("--out", help="query: write the result to this file (CSV or .parquet) "
                   "instead of showing it")
    p.add_argument("--reset", action="store_true", help="exec: start from a fresh namespace")
    p.add_argument("--part", type=int, help="look: only this part of a tall page (1, 2, ...)")
    p.add_argument("--hold", action="store_true", help="close: leave it PAUSED, reason held")
    p.add_argument("--summary", help="close: the step's summary (default: the facts)")
    p.add_argument("--force", action="store_true", help="close someone else's studio")
    p.set_defaults(func=cmd_studio)

    p = sub.add_parser("note", help="send a note to a packet, running or not",
                       description="Queue a note from the owner (docs/interaction.md §6a). "
                       "A running step gets it after its next tool call; otherwise the next "
                       "step's prompt shows it. The packet's state does not change.")
    p.add_argument("target", help="WPID (or unique prefix)")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("-m", "--message", help="the note")
    g.add_argument("--note-file", help="the note, from a file (- for stdin)")
    p.add_argument("--wake", action="store_true", help="a SLEEPING packet runs now")
    p.add_argument("--owner", action="store_true",
                   help="for an agent passing on what the user said: the note counts as the "
                   "user's. Otherwise an agent's note to another packet is marked as from "
                   "the parent packet or another packet (docs/sub-packets.md §3)")
    p.set_defaults(func=cmd_note)

    p = sub.add_parser("parent", help="show or set which packet a sub-packet belongs to",
                       description="docs/sub-packets.md §2. With only a packet: its parent and "
                       "its sub-packets.")
    p.add_argument("target", help="WPID (or unique prefix), project name or directory")
    g = p.add_mutually_exclusive_group()
    g.add_argument("parent", nargs="?", help="its new parent")
    g.add_argument("--none", action="store_true", help="it has no parent")
    p.set_defaults(func=cmd_parent)

    p = sub.add_parser("tree", help="a project's packets as a tree; hold, freeze or thaw them all",
                       description="Every packet of the project, closed ones too in a managed "
                       "project: state, cost, the plan item and decision behind it, and what "
                       "came of it. The operations act on the packet you name and all under it.")
    p.add_argument("target", help="WPID (or unique prefix), project name or directory")
    p.add_argument("--json", action="store_true")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--hold", action="store_true", help="start nothing new in it")
    g.add_argument("--release", action="store_true", help="end the hold")
    g.add_argument("--freeze", action="store_true",
                   help="put it away for months: off the boards, with a page on where it stood")
    g.add_argument("--thaw", action="store_true",
                   help="take it up again: its top packet looks at what changed, then asks you")
    p.add_argument("-m", "--message", help="hold, freeze: why")
    p.add_argument("--force", action="store_true",
                   help="freeze even with work that is saved nowhere else")
    p.set_defaults(func=cmd_tree)

    p = sub.add_parser("fund", help="add money to a managed project, or show what is left",
                       description="docs/managed-trees.md §6. One budget for the top packet and "
                       "everything under it. When it runs out, running steps finish and the rest "
                       "wait until you add to it. Your own sessions are not counted.")
    p.add_argument("target", help="WPID (or unique prefix), project name or directory")
    p.add_argument("usd", nargs="?", type=float, help="dollars to add; without it, show the state")
    p.add_argument("--gate", help="what this money is for, a short name")
    p.add_argument("--spent", type=float, default=0.0,
                   help="first gate only: dollars of it already spent")
    p.add_argument("--report-at", type=float,
                   help="dollars of this gate at which the top packet reports (default 2/3)")
    p.set_defaults(func=cmd_fund)

    p = sub.add_parser("rules", help="a managed project's rules, and the drafts waiting for you",
                       description="The project drafts rules from your answers; you decide. "
                       "Drafts also come with its next questions, and on the board's Tree page.")
    p.add_argument("target", help="WPID (or unique prefix), project name or directory")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--adopt", type=int, metavar="N", help="adopt draft N; -m: in your words")
    g.add_argument("--reject", type=int, metavar="N", help="turn draft N down; -m: why")
    p.add_argument("-m", "--message")
    p.set_defaults(func=cmd_rules)

    p = sub.add_parser("decisions", help="what you decided in a managed project, and how well "
                       "it can be predicted",
                       description="docs/project-learning.md §3. Brings docs/dev/decisions.md of "
                       "the managed packet up to date from the journals and prints a count per "
                       "kind of question.")
    p.add_argument("target", help="WPID (or unique prefix), project name or directory")
    p.add_argument("--dir", help="write there instead of the packet's docs/dev; it need not "
                   "be managed")
    p.add_argument("--predict", action="store_true",
                   help="have a model predict each answer from the ones before it (costs money)")
    p.add_argument("--model", help="the model for --predict")
    p.add_argument("--overturn", metavar="D-NNN",
                   help="change a decision: -m gives the new answer; those it affects are told")
    p.add_argument("-m", "--message", help="with --overturn: the new answer")
    p.set_defaults(func=cmd_decisions)

    p = sub.add_parser("handoff", help="hand a packet back to the runner, with a note",
                       description="Answer a packet's question (NEEDS_INPUT), or hand back a "
                       "PAUSED or FAILED one: it becomes RUNNABLE, and the next step's prompt "
                       "shows the question and your note. A project name hands off each of "
                       "its NEEDS_INPUT, PAUSED and FAILED packets.")
    p.add_argument("target", help="WPID (or unique prefix), project name or directory")
    g = p.add_mutually_exclusive_group()
    g.add_argument("-m", "--message", help="the note for the next step, e.g. the answer")
    g.add_argument("--note-file", help="the note, from a file (- for stdin)")
    p.add_argument("--force", action="store_true",
                   help="hand off a root held for setup even if doctor finds something missing")
    p.add_argument("--after-me", action="store_true",
                   help="start only once nobody is working on it (you close the editor; "
                   "docs/collaboration.md §5.2); by default it starts even while you are")
    p.set_defaults(func=cmd_admin)

    p = sub.add_parser("next", help="give a stopped packet its next batch of work",
                       description="Replace a stopped packet's instruction (COMPLETED, "
                       "NEEDS_INPUT, PAUSED or FAILED) and hand it to the runner. From "
                       "COMPLETED the finished state/outline.md moves to state/history/. "
                       "Work repos with uncommitted changes refuse it (docs/dash-tasks.md §6).")
    p.add_argument("target", help="project name (its root), or WPID (or unique prefix)")
    p.add_argument("-f", "--file", help="the new instruction, from a file (- for stdin)")
    p.add_argument("--draft", action="store_true",
                   help="use the draft saved on the board (its note and options too)")
    p.add_argument("-m", "--message", help="a note for the next step")
    p.add_argument("--archive-outline", dest="archive", action=argparse.BooleanOptionalAction,
                   default=None, help="move state/outline.md to state/history/ "
                   "(default: only from COMPLETED)")
    p.add_argument("--carry-session", action="store_true",
                   help="the first step resumes the last step's session (its cache has "
                   "usually expired, so the first call costs the whole context again)")
    p.add_argument("--force", action="store_true", help="hand off with uncommitted changes")
    p.set_defaults(func=cmd_next)

    p = sub.add_parser("request", help="hand work to another project's agent, and bring "
                       "the result back", description="A packet's brief in "
                       "state/requests/<id>.md goes to the root of another project, new or "
                       "stopped; when that finishes, its outcome comes back as a note "
                       "(docs/delegation.md).")
    rsub = p.add_subparsers(dest="op", required=True)
    rp = rsub.add_parser("send", help="send a request")
    rp.add_argument("target", help="the requester: WPID (or unique prefix) or project name")
    rp.add_argument("id", help="the brief, state/requests/<id>.md")
    rp.add_argument("--to", help="the project that does it (default: the brief's to:)")
    rp.add_argument("--dir", help="where a new project goes (default: next to the "
                    "requester's project)")
    rp.add_argument("--external", metavar="NOTE",
                    help="no packet: you take it elsewhere; finish with `wpk request done`")
    rp.add_argument("--force", action="store_true",
                    help="send to an existing project even with uncommitted changes in its "
                    "work repos")
    rp.set_defaults(func=cmd_request)
    rp = rsub.add_parser("list", help="the requests, from the index")
    rp.add_argument("target", nargs="?", help="only this packet's (sent or received)")
    rp.set_defaults(func=cmd_request)
    rp = rsub.add_parser("done", help="deliver a result by hand")
    rp.add_argument("target", help="the requester: WPID (or unique prefix) or project name")
    rp.add_argument("id")
    g = rp.add_mutually_exclusive_group(required=True)
    g.add_argument("-m", "--message", help="the result")
    g.add_argument("--note-file", help="the result, from a file (- for stdin)")
    rp.set_defaults(func=cmd_request)
    rp = rsub.add_parser("cancel", help="withdraw a request; a delegate that never ran "
                         "stays paused")
    rp.add_argument("target", help="the requester: WPID (or unique prefix) or project name")
    rp.add_argument("id")
    rp.add_argument("-r", "--reason", help="why (the requester's prompt shows it)")
    rp.set_defaults(func=cmd_request)
    rp = rsub.add_parser("sync", help="deliver finished requests now")
    rp.set_defaults(func=cmd_request, target=None)

    p = sub.add_parser("answer", help="answer a packet's open questions and hand it off",
                       description="Answer the questions of a NEEDS_INPUT packet (`wpk show` "
                       "lists them) as id=answer pairs. A yes to a question that grants tools "
                       "allows them first, and an answer a question's `sets` names applies those "
                       "settings (step_budget_usd up to max_step_budget_usd). Then the packet is handed off, and the next step "
                       "sees each question with its answer.")
    p.add_argument("target", help="WPID (or unique prefix), project name, or a packet directory")
    p.add_argument("answers", nargs="*", metavar="id=answer")
    p.add_argument("-p", "--project-wide", action="append", default=[], metavar="ID",
                   help="the answer to ID holds for the whole managed project")
    p.add_argument("-r", "--take-recommendations", action="store_true",
                   help="answer every question not given with its recommendation")
    g = p.add_mutually_exclusive_group()
    g.add_argument("-m", "--message", help="a note for the next step as well")
    g.add_argument("--note-file", help="the note, from a file (- for stdin)")
    p.add_argument("--force", action="store_true",
                   help="a request a yes sends goes to its project even with uncommitted "
                   "changes there")
    p.set_defaults(func=cmd_answer)

    p = sub.add_parser("resolve", help="talk a packet's open questions through in a new "
                       "Claude session, which ends by answering them",
                       description="docs/question-ux-plan.md §2. Starts a fresh interactive "
                       "session in the packet folder, given the questions in full and where "
                       "the agent's notes are. It explains each question in your terms, and "
                       "when you agree, records the answers with `wpk answer`.")
    p.add_argument("target", nargs="?", default=None,
                   help="WPID (or unique prefix), project name or directory (default: this "
                   "packet, $WPK_WPID or .)")
    p.add_argument("--print", action="store_true",
                   help="print the opening message instead of starting a session")
    p.set_defaults(func=cmd_resolve)

    for op, h in (("allow", "add tools to a project's allowed_tools"),
                  ("deny", "remove tools from a project's allowed_tools")):
        p = sub.add_parser(op, help=h, description=h.capitalize() + ", e.g. Bash or "
                           "'Bash(git commit *)'. Fails while a step is running.")
        p.add_argument("target", help="project name or directory, or a packet in it")
        p.add_argument("tools", nargs="+", metavar="tool")
        p.set_defaults(func=cmd_config)

    p = sub.add_parser("set", help="change a project setting",
                       description="Set project.toml keys: model, harness, profile, tz, "
                       "step_timeout, max_attempts, step_budget_usd, step_context_tokens, "
                       "carry_session, carry_ttl, carry_factor, permission_mode. Values are "
                       "TOML (3, 2.5, true, \"30m\") or plain strings; key= removes a key. "
                       "A new model also goes to the root packet and to packets on the old one.")
    p.add_argument("target", help="project name or directory, or a packet in it")
    p.add_argument("pairs", nargs="+", metavar="key=value")
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("doctor", help="what a project's setup has, what it lacks, and "
                       "what to do", description="Check a project's setup (docs/setup.md "
                       "§3): tools, work repos, inputs, the instruction, limits. Each missing "
                       "item comes with a command to fix it. Exit status 0 when nothing is "
                       "missing. With no project: the tools, and a line per project.")
    p.add_argument("target", nargs="?", help="project name or directory, or a packet in it")
    p.add_argument("--json", action="store_true", help="print the checks as JSON")
    p.add_argument("--run", action="store_true", help="run the [setup] smoke commands first")
    p.add_argument("--fix", action="store_true", help="run the fixes marked safe")
    p.add_argument("-v", "--verbose", action="store_true", help="details for every check")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("setup", help="set a project up, in a guided TUI with a shell",
                       description="The setup wizard (docs/setup.md §6). With --apply, do "
                       "what [setup] in project.toml asks that is not done yet (clones, "
                       "inputs, links), then print the doctor's report.")
    p.add_argument("target", nargs="?", help="project name or directory (none: a new one)")
    p.add_argument("--apply", action="store_true", help="no TUI: apply [setup], then doctor")
    p.set_defaults(func=cmd_setup)

    p = sub.add_parser("path", help="print a project's directory, or a part of it",
                       description="Print the project's directory (where you set it up), "
                       "its work/ or an entry in it, where inputs go now (--state: the "
                       "root's state/ until the first step, then the root packet's), or "
                       "the root packet. For example: cd $(wpk path dvs-enh --work dv-solve)")
    p.add_argument("target", help="project name or directory, or a packet")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--work", nargs="?", const="", metavar="NAME", help="work/, or work/NAME")
    g.add_argument("--state", action="store_true", help="the state/ that inputs go to now")
    g.add_argument("--packet", action="store_true", help="the root packet")
    p.set_defaults(func=cmd_path)

    p = sub.add_parser("shell", help="a shell at a project's root",
                       description="Start $SHELL in the project's directory (in work/<name> "
                       "when there is exactly one entry), with WPK_PROJECT, WPK_PROJECT_DIR, "
                       "WPK_WPID, WPK_PACKET and WPK_WORK set.")
    p.add_argument("target", help="project name or directory, or a packet")
    p.add_argument("--repo", help="start in work/REPO")
    p.set_defaults(func=cmd_shell)

    p = sub.add_parser("add-input", help="copy files into a project's state/",
                       description="Copy plan documents and other inputs into state/ (the "
                       "project's until the first step, then the root packet's; never into a "
                       "repo), and record them in [setup].")
    p.add_argument("target", help="project name or directory")
    p.add_argument("files", nargs="+")
    p.add_argument("--force", action="store_true", help="replace a file that differs")
    p.set_defaults(func=cmd_add_input)

    p = sub.add_parser("add-smoke", help="add a build or test command for doctor --run",
                       description="Add a [[setup.smoke]] command: `wpk doctor --run` runs "
                       "it in the work repo and times it before the hand-off.")
    p.add_argument("target", help="project name or directory")
    p.add_argument("command")
    p.add_argument("--repo", help="run in work/REPO (default: the only work repo)")
    p.set_defaults(func=cmd_add_smoke)

    p = sub.add_parser("instruct", help="write a project's first instruction",
                       description="Edit the first instruction in $EDITOR, or set it from a "
                       "file: the project's prompt.md until the first step (it becomes the "
                       "memento then), the root packet's memento.md after. --template starts "
                       "from one of: list, outline, plan-only.")
    p.add_argument("target", help="project name or directory, or a packet")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--file", help="the instruction, from a file (- for stdin)")
    g.add_argument("--template", choices=("list", "outline", "plan-only"))
    p.set_defaults(func=cmd_instruct)

    p = sub.add_parser("tick", help="run every due packet once (one scheduler pass)",
                       description="Find due packets in every registered project and run "
                       "`wpk step` on them, oldest-due first.")
    p.add_argument("-j", "--jobs", type=int, help="steps at once (default: max_concurrent)")
    p.add_argument("--until-idle", action="store_true",
                   help="repeat passes until nothing is due")
    p.add_argument("--max-steps", type=int, help="stop after this many steps in all")
    p.add_argument("--dry-run", action="store_true", help="list what is due; run nothing")
    p.add_argument("--project", help="only this project")
    p.set_defaults(func=cmd_tick)

    p = sub.add_parser("sched", help="the pool: its queue with reasons, and halt, stop, "
                       "resume, hold", description="Without an operation: the pool's mode, "
                       "what its jobs hold, and every due packet in the order it would start, "
                       "with what holds it back (docs/scheduler.md §6). halt: running steps "
                       "finish, nothing new starts. stop: running steps are killed and their "
                       "attempts not counted (needs -m). resume: run again. hold/release: "
                       "start nothing in one project. jobs: each job record. doctor: can this pool run "
                       "steps (batch commands, a probe job: shared file system, wpk and claude "
                       "on a node, clock skew)?")
    p.add_argument("op", nargs="?", choices=("show", "halt", "stop", "resume", "hold",
                                             "release", "jobs", "doctor"))
    p.add_argument("--no-probe", action="store_true",
                   help="doctor: do not submit the probe job")
    p.add_argument("project", nargs="?", help="hold, release: the project")
    p.add_argument("-m", "--message", help="why (shown on the board)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_sched)

    p = sub.add_parser("prio", help="set the priority class of a project or packet",
                       description="Classes, highest first: urgent, high, normal (the "
                       "default), low, background. A packet without its own class has its "
                       "project's (docs/scheduler.md §3).")
    p.add_argument("target", help="project name, or a packet (WPID prefix)")
    p.add_argument("cls", nargs="?", metavar="CLASS")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--clear", action="store_true", help="back to the project's (or normal)")
    g.add_argument("--next", action="store_true", help="run this packet next, once")
    p.set_defaults(func=cmd_prio)

    p = sub.add_parser("size", help="set the job size of a project or packet",
                       description="The job a step runs in: a size from [sched.sizes] in "
                       "config.toml (docs/scheduler.md §5.2). A memento's size: wins for "
                       "one step.")
    p.add_argument("target", help="project name, or a packet (WPID prefix)")
    p.add_argument("size", nargs="?")
    p.add_argument("--clear", action="store_true", help="back to the project's (or the default)")
    p.set_defaults(func=cmd_size)

    p = sub.add_parser("dash", help="serve the web board",
                       description="Serve the board: every registered project by state, "
                       "with packet trees, timelines and step transcripts, and forms to create, "
                       "set up, answer and hand off tasks (docs/dash-tasks.md). "
                       "Listens on 127.0.0.1 and, with --tailnet or [server] tailnet = true "
                       "in config.toml, on this node's tailnet addresses, where only your "
                       "tailnet login gets in (docs/server.md).")
    p.add_argument("--host", help="listen only on this address instead; not loopback "
                   "means tailnet identity is checked")
    p.add_argument("--port", type=int, help="port (default [server] port, 7878)")
    p.add_argument("--tailnet", action=argparse.BooleanOptionalAction, default=None,
                   help="also listen on the tailnet (default [server] tailnet)")
    p.add_argument("--run", action=argparse.BooleanOptionalAction, default=None,
                   help="run due packets in this process, as `wpk tick` would, and start "
                   "a step as soon as the board hands a packet off (default [server] run)")
    p.add_argument("-j", "--jobs", type=int, help="with --run: steps at once "
                   "(default: max_concurrent)")
    p.set_defaults(func=cmd_dash)

    p = sub.add_parser("serve", help="run wpkd: the board and the scheduler, in one process",
                       description="The same as `wpk dash --run`, for a login node or a "
                       "server: with [server] listen = \"unix\" the board is on "
                       "$WPK_HOME/run/wpkd.sock, reached with `ssh -L` (`wpk url` prints "
                       "the line). One wpkd per home, by $WPK_HOME/wpkd.lease, across hosts "
                       "that share the home (docs/scheduler.md §7.1).")
    p.add_argument("--detach", action="store_true",
                   help="start in the background; log in $WPK_HOME/log/wpkd.log")
    p.add_argument("--ensure", action="store_true",
                   help="start in the background unless a wpkd already runs (for cron)")
    p.add_argument("--stop", action="store_true",
                   help="stop this home's wpkd (SIGTERM; running steps are waited for)")
    p.add_argument("--restart", action="store_true",
                   help="restart this home's wpkd in place (SIGUSR2): new code and config, "
                   "web VS Code servers and their sessions kept; running steps are waited "
                   "for first")
    p.add_argument("--force", action="store_true",
                   help="with --restart: do not wait for running steps; the new wpkd "
                   "adopts them")
    p.add_argument("--wait", type=float, default=30, metavar="S",
                   help="with --stop or --restart: seconds to wait (default 30)")
    p.add_argument("--port", type=int, help="port (default [server] port, 7878)")
    p.add_argument("-j", "--jobs", type=int, help="steps at once (default: the pool's jobs)")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("ide", help="open a packet or a work folder in VS Code",
                       description="Write or refresh the packet's VS Code workspace and print "
                       "links that open it: desktop VS Code over Remote-SSH, VS Code on this "
                       "machine, and web VS Code under the board's /ide/ ([ide] web = true). "
                       "With REPO, open that folder of work/ instead: your clone, or with "
                       "--packet the packet's worktree of it. See docs/vscode-plan.md.")
    p.add_argument("target", help="project name or directory, or a packet")
    p.add_argument("repo", nargs="?", help="an entry of the project's work/")
    p.add_argument("--packet", action="store_true",
                   help="with REPO: the packet's worktree, not your clone")
    p.add_argument("--open", action="store_true",
                   help="open it with `code` (in a VS Code terminal, or with a display)")
    p.add_argument("--look", action="store_true",
                   help="open it without taking it from the runner (by default, opening "
                   "it makes it yours until you hand it back)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_ide)

    p = sub.add_parser("desktop", help="the desktop tab of this VS Code's server",
                       description="In a terminal of web VS Code with [desktop] enabled: "
                       "print the URL of the desktop tab, where windows of GUI programs "
                       "started here appear, and what is on it. See docs/desktop.md.")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_desktop)

    p = sub.add_parser("url", help="print the running board's URLs",
                       description="Print the URLs the running `wpk dash` listens on.")
    p.set_defaults(func=cmd_url)

    p = sub.add_parser("login", help="sign a browser in to a board",
                       description="Sign in the browser showing CODE on a board's login "
                       "page, as the Unix user running this command (docs/unix-login.md).")
    p.add_argument("code", help="the code the login page shows, like K7QF-29XA")
    p.add_argument("--home", help="the board's runner home, if it is not yours "
                   "(the login page shows it)")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("step", help="run one step of a packet",
                       description="Run exactly one step. Exit status: 0 committed, "
                       "1 attempt failed, 2 not runnable, 3 lease held, 4 usage error.")
    p.add_argument("target", help="WPID (or unique prefix), project name, or a packet or project directory")
    p.add_argument("--force", action="store_true",
                   help="run even if the packet is not due or not RUNNABLE")
    p.add_argument("--lost", metavar="REASON",
                   help="the scheduler ended the last attempt (Stop now, the farm took "
                   "the slot): if it is unfinished, record it without counting it")
    p.set_defaults(func=cmd_step)

    p = sub.add_parser("recover", help="finish or clean up a crashed step; run no model")
    p.add_argument("target", help="WPID (or unique prefix), project name, or a packet or project directory")
    p.set_defaults(func=cmd_recover)
    groups = add_plugin_groups(sub, set(sub.choices))
    if groups:
        w = max(len(n) for n, _ in groups)
        parser.formatter_class = argparse.RawDescriptionHelpFormatter
        parser.epilog = "plugin commands:\n" + "\n".join(
            "  %-*s  %s" % (w, n, h) for n, h in groups)
    return parser


CLI_GROUP = "work_packet.cli"


def add_plugin_groups(sub, core):
    """``wpk <group> <command>`` from the ``work_packet.cli`` entry points
    (design E2). The object (or class, made with no arguments) has ``name``
    (default: the entry point's name), ``help`` and ``add_commands(parser)``,
    which adds the group's commands to ``parser``; a command sets
    ``run=fn`` and is called as ``fn(args, h)`` with the runner home. A name
    of a core command or of an earlier group is refused (``wpk doctor``
    says why). Returns [(name, help)] of the groups added."""
    from . import plugins
    out = []
    for p in plugins.load(CLI_GROUP):
        if not p.ok:
            continue
        obj = p.obj
        try:
            if isinstance(obj, type):
                obj = obj()
            name = getattr(obj, "name", "") or p.name
            add = obj.add_commands
        except Exception as e:        # noqa: BLE001  a plugin must not stop wpk
            p.error = "%s: %s" % (type(e).__name__, e)
            continue
        if name in core:
            p.error = "the group name %r is a wpk command (%s not used)" % (name, p.value)
            continue
        help_ = getattr(obj, "help", "") or ""
        g = sub.add_parser(name, description=help_ or None)
        g.set_defaults(func=_run_plugin, group_parser=g)
        try:
            add(g)
        except Exception as e:        # noqa: BLE001
            p.error = "%s: %s" % (type(e).__name__, e)
            g.set_defaults(func=_broken_plugin, plugin_error=p.error)
        core.add(name)
        out.append((name, help_))
    return out


def _run_plugin(args):
    run = getattr(args, "run", None)
    if run is None:
        args.group_parser.print_help(sys.stderr)
        return 2
    from . import registry
    rc = run(args, registry.home())
    return 0 if rc is None else int(rc)


def _broken_plugin(args):
    print("wpk %s: the plugin did not load: %s" % (args.cmd, args.plugin_error),
          file=sys.stderr)
    return 2


def main(argv=None) -> int:
    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    after = None
    if argv[:1] == ["schedule"] and "--" in argv:   # argparse would take its options for ours
        i = argv.index("--")
        argv, after = argv[:i], argv[i + 1:]
    args, rest = parser.parse_known_args(argv)
    if getattr(args, "func", None) is cmd_schedule:
        if after is not None and args.op != "add":
            parser.error("only `wpk schedule add` takes a command")
        args.command = after
    if rest and getattr(args, "func", None) is cmd_start and all("=" in r for r in rest):
        args.values += rest           # key=value after an option
    elif rest and getattr(args, "func", None) is cmd_studio \
            and not any(r.startswith("-") for r in rest):
        args.target += rest           # the packet, code or SQL after an option
    elif rest:
        parser.error("unrecognized arguments: %s" % " ".join(rest))
    if args.cmd is None:
        parser.print_help(sys.stderr)
        return 2
    return args.func(args)
