"""Starts a long job and sleeps on it; when it is back, finishes."""

import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def run(prompt, fault, model):
    if "## Jobs" in prompt:
        common.finish({"resume": "done"}, "", "The job is back.\n", fault)
        return "back"
    cmd = os.environ["FAKE_JOB"]
    out = subprocess.run([sys.executable, "-m", "work_packet", "job", "submit", "--time", "10m", "--name",
                          "regress", "--wait", "0", "--", cmd], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    common.finish({"resume": "wait job regress"}, "Look at the result.\n", "Started it.\n", fault)
    return "started"
