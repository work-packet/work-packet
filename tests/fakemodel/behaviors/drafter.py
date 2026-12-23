"""The top packet of a managed project: drafts a rule from the decisions it is shown."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def run(prompt, fault, model):
    if "decisions, to learn from" not in prompt:
        return "nothing to learn from"
    common.finish({"resume": "done", "rules": [
        {"do": "add", "text": "Never release with a check switched off.",
         "because": ["D-001", "D-002"], "why": "it stays off"}]}, "", "Drafted.\n", fault)
    return "drafted"
