"""A parent and its sub in a managed project (upward.py): the sub asks what the charter
settles, then finishes; the parent answers it, then accepts the work."""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

LINE = "The planner decides how a gate is split into packets, their order and briefs."


def run(prompt, fault, model):
    if prompt.startswith("wpk: your turn ended"):
        return "no change"
    if "Waiting for your decision" in prompt:
        if "Review `kid`" in prompt:
            common.finish({"resume": "done", "review": [
                {"packet": "kid", "verdict": "accept", "checked": "ran it"}]}, "", "Good.\n", fault)
            return "accepted"
        because = os.environ.get("WPK_FAKE_BECAUSE", LINE)
        common.finish({"resume": "done", "answer": [
            {"packet": "kid", "id": "split", "answer": "two", "because": because}]}, "",
            "Answered.\n", fault)
        return "answered"
    if "Answer: two" in prompt:
        common.finish({"resume": "done"}, "", "Split in two.\n", fault)
        return "finished"
    common.finish({"resume": "now", "ask": [{"id": "split", "q": "One or two?",
                                             "recommend": "two",
                                             **json.loads(os.environ.get("WPK_FAKE_MORE", "{}"))}]},
                  "Go on.\n", "Asked.\n", fault)
    return "asked"
