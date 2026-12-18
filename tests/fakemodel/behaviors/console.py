"""The console's agent (docs/console.md, C2): echo the question.

``sleep`` in the question makes it wait 30 s first, to be cancelled;
``nap``: 2 s first, for what is sent meanwhile; ``propose`` makes it propose two
slash commands, one read-only; ``choose``: a command and an /ask (it waits).
"""

import os
import time


def run(prompt, fault, model):
    if "sleep" in prompt:
        time.sleep(30)
    if "nap" in prompt:
        time.sleep(2)
    if "choose" in prompt:
        return "I can pause it:\n\n```\n/pause\n```\n\n/ask Pause it now? | yes | not yet\n"
    if "propose" in prompt:
        return "It looks stuck. Here is its state:\n\n    /show\n\nTo stop it:\n`/pause`\n"
    return "You asked: %s [model %s, cwd %s]" % (prompt.strip(), model, os.getcwd())
