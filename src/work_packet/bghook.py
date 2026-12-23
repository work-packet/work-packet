"""PreToolUse hook: refuse a Bash call that asks to run in the background, one whose
timeout runs past the step's deadline, a push
or pull request the push guard holds (``guard.py``: every packet), and in a packet wpk delivers (``WPK_DELIVER`` set: docs/agent-dispatch.md §5.4), a
``git push``: wpk pushes the branch itself when the packet completes.

A step ends with the model's turn, so a background task's result never
reaches it: steps 16 and 17 of the dv-solve trial each started a check in
the background, ended the turn to wait for it and never wrote a memento
(docs/experiments/dvs-enh-steps.md). Exit status 2 blocks the call and
shows the message to the model.

Standalone on purpose, like ``ctxhook.py``: ``guard`` is loaded only for a command
that mentions a push or ``gh``. An error lets the call through, except the guard's
own in a repo it guards.
"""

import json
import os
import re
import sys
import time

MSG = ("wpk: background tasks are not available in a step: the step ends with "
       "your turn, so a background task's result never reaches you. Run the "
       "command in the foreground with a timeout, sending long output to a "
       "file.")


LATE_MSG = ("wpk: this command may run for %d minutes, but the step is stopped in %d, and "
            "its uncommitted work is lost then. Give it a shorter timeout, or start it with "
            "`wpk job submit` and end the step with `resume: wait job <name>`.")
MARGIN_S = 120          # time to write the memento after the command

PUSH_MSG = ("wpk: do not push from a step: wpk delivers this packet's branch itself "
            "when it completes ([deliver] %s). Commit your work on the branch you are on "
            "and carry on.")
# `git push`, `git -C dir push`, `git --no-pager push`: at the start of a command.
_PUSH = re.compile(r"(?:^|[;&|(`\n]|\$\()\s*(?:\S+=\S*\s+)*git"
                   r"(?:\s+(?:-[Cc]\s+\S+|--?[\w-]+(?:=\S+)?))*\s+push\b")


def blocked(event):
    inp = event.get("tool_input") if isinstance(event, dict) else None
    return isinstance(inp, dict) and bool(inp.get("run_in_background"))


def late(event, env, now=None):
    """The refusal of a command whose timeout runs past the step's deadline
    (``WPK_DEADLINE``, epoch seconds), or None. One that names no timeout has Claude
    Code's short default."""
    inp = event.get("tool_input") if isinstance(event, dict) else None
    ms = inp.get("timeout") if isinstance(inp, dict) else None
    try:
        left = float(env["WPK_DEADLINE"]) - (time.time() if now is None else now)
        s = float(ms) / 1000
    except (KeyError, TypeError, ValueError):
        return None
    if s + MARGIN_S <= left:
        return None
    return LATE_MSG % (round(s / 60), max(0, left // 60))


def pushes(event):
    inp = event.get("tool_input") if isinstance(event, dict) else None
    cmd = inp.get("command") if isinstance(inp, dict) else None
    return isinstance(cmd, str) and bool(_PUSH.search(cmd))


def held(event):
    """The push guard's refusal, or None."""
    inp = event.get("tool_input") if isinstance(event, dict) else None
    cmd = inp.get("command") if isinstance(inp, dict) else None
    if not isinstance(cmd, str) or not re.search(r"\bpush\b|\bgh\b|\bguard\b", cmd):
        return None
    here = os.path.dirname(os.path.abspath(__file__))
    if sys.path and os.path.abspath(sys.path[0]) == here:   # run by path (guard.clean_path)
        sys.path[0] = os.path.dirname(here)
    from work_packet import guard
    return guard.hook(event)


def main(environ=None):
    env = os.environ if environ is None else environ
    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    if blocked(event):
        sys.stderr.write(MSG + "\n")
        return 2
    why = late(event, env)
    if why:
        sys.stderr.write(why + "\n")
        return 2
    if env.get("WPK_DELIVER") and pushes(event):
        sys.stderr.write(PUSH_MSG % env["WPK_DELIVER"] + "\n")
        return 2
    why = held(event)
    if why:
        sys.stderr.write(why + "\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
