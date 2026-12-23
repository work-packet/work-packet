"""A master packet (docs/sub-packets.md §3): asks for a yes to item 2a, sends it, and at
its report accepts the work and finishes."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

BRIEF = "---\ntitle: Do 2a\nto: %s\nitem: 2a\n---\n## Task\nIt.\n"


def run(prompt, fault, model):
    if prompt.startswith("wpk: your turn ended"):       # the nudge: it insists
        return "no change"
    if "result of a request, from" in prompt:
        m = {"resume": "done"}
        if os.environ.get("WPK_FAKE_CLOSE") != "no":
            m["review"] = [{"packet": "worker", "verdict": "accept", "checked": "ran it"}]
        common.finish(m, "", "2a is back.\n", fault)
        return "finished"
    if "Send 2a." in prompt:
        common.write(".pending/state/requests/two.md",
                     BRIEF % os.environ.get("WPK_FAKE_TO", "worker"))
        common.finish({"resume": "wait request two", "send": ["two"]}, "Read what came back.\n",
                      "Sent 2a.\n", fault)
        return "sent"
    common.finish({"resume": "now", "ask": [{"id": "p", "q": "Go on with 2a?", "plan": [
        {"item": "2a", "to": "worker"}]}]}, "Send 2a.\n", "Asked.\n", fault)
    return "asked"
