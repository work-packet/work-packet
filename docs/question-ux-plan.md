# Questions the owner can understand

The questions packet agents post with `ask:` are often hard to understand on
the board. They are written as notes to the agent's own plan. The
fw-hdl-sync packet (steps 0584–0618) is the example:

- They point at text the owner can't see ("§11.2", "plan K8.1").
- They open with an implementation limit, not the owner's goal.
- They hide the earlier decision they rest on, so the owner can't reject
  it. In that case the owner did reject it, after digging it out in a
  separate Claude session.
- The options say nothing about what they cost.
- Eleven rubber-stamp items arrive mixed in with the real decisions.
- The same question is asked three times unchanged.

## 1. Better questions at the source: built (2026-11-17)

- **`ask:` fields** (`questions.py`, docs/interaction.md §2):
  - `context`: the situation and a short example in the owner's terms.
  - `premise`: the earlier decision the question rests on.
  - `tradeoffs`: `{answer: what it costs}`.
  - `why`: the reason for the recommendation.
  - `weight: decide | confirm`.
- **Protocol** (`prompts/protocol.md`): write for an owner who hasn't read
  the notes, use no §/plan references, use few real decisions, never
  re-ask unchanged, and expect an answer outside the choices. The example
  shows all of the fields.
- **Board** (`dash/templates/_answer.html`):
  - shows the context, premise, a tradeoff on each choice, and the
    recommendation with its reason;
  - folds confirms after the decisions, pre-filled;
  - adds an **Other** box (`o.<id>`, which beats the radio button) so the
    owner can answer outside the choices or reject the premise.
- **Text views**: `wpk show` and the console's `/questions` show the
  new fields.
- **Tests**: `tests/test_ask.py`, `tests/test_dash.py`.

Not done: the hand-off section of the next step's prompt still lists only
`q` and the answer. The agent wrote the rest, so it can re-read its own
memento.

## 2. A "question resolution" mode: built (2026-11-18)

A dedicated mode with a **fresh** session, not a resume of the step's
session (the owner's choice).

- **`wpk resolve [target] [--print]`** (`cli.py`, `resolve.py`) runs
  `claude --append-system-prompt <mode> <brief>` in the packet folder,
  like `wpk kickoff`. A codex harness gets the mode text first in its one
  prompt. `--print` prints the brief. With no open questions, it says so.
- **The mode** (`prompts/resolve.md`):
  - read what a question refers to before talking about it;
  - give an orientation, then the real decisions one at a time;
  - for each, give the decision in the owner's terms, a concrete example
    built from the real code, the premise quoted with its file, and the
    options with costs and its own view;
  - handle confirms last;
  - don't edit the packet's files;
  - finish by showing the answers and a note written for a next step that
    hasn't seen the conversation, then, once the owner agrees, run `wpk
    answer <wpid> id=… --note-file -`.
- **The brief** (`resolve.brief`):
  - the questions in full (`questions.as_text`, shared with `wpk show`);
  - the memento body (what the agent will do after the answers);
  - the packet folder, `state/` and the asking step's folder;
  - the answer command and the question ids.
- **`wpk answer --note-file F|-`**, so a long decision note doesn't have
  to be squeezed into a `-m` argument.
- **Board:** see "In the dash" below.
- **VS Code:** legacy-layout workspaces get a "wpk: resolve questions"
  task. Packet-layout packets have no workspace file, so they get no task.
- **Tests:** `tests/test_resolve.py`, plus updates in `test_dash.py` and
  `test_ide.py`.

Decision: a redesign goes in the hand-off note, not in edits to `state/`.
The session doesn't touch the packet's files. The next step reads the
note under "Hand-off" and updates its own plan.

### In the dash (2026-11-18)

When the board's server runs shells (and xterm is vendored), the answer form
has a **Hard to follow?** panel. **Talk it through with Claude** opens the
same session in an in-page terminal:

- **Page** (`dash/resolve.js`): loads xterm on first use and opens the shell
  WebSocket with `{token, resolve: <wpid>}`. The page names only the
  packet. While a session is open, it sets `data-live-hold`, so
  `live.js` doesn't swap the page out from under it. The sid is kept per
  packet in `sessionStorage`, so a reload reattaches. **End session**
  closes it. When it exits, the panel offers **Reload**.
- **Server** (`dash/app.py` `_resolve_session`, `shell_ws`): checks that
  the wpid is in this project, isn't running or taken, and has open
  questions. It builds the argv itself (`resolve.harness`/`resolve.argv`,
  shared with `wpk resolve`), runs it in the packet folder with
  `resolve.env` (sets `WPK_WPID`, drops `CLAUDECODE`), and tags the
  session with `wpid`. `Shells.of_project` leaves such sessions out, so
  compose's shell tabs don't show them.
- Without shells, the form shows the `wpk resolve <wpid8>` hint instead.
- **Tests:** `test_dash_tasks.py::test_websocket_resolve_session` (a fake
  `claude` on the PATH) and
  `test_dash.py::test_answer_form_offers_resolve_when_shells_run`.

Not done (candidates):
- A check in a real browser against a real `claude`. So far only the
  server and WebSocket side have been tested.
- A session left open after the packet moves on (answered elsewhere) has
  no panel to reattach from. It ends after the shell idle timeout (30 min
  detached).
- Recording that a session resolved the questions: `actions.answer` is
  called with `by` = the server's user, the same as any CLI answer.
- A real-model trial on a packet with hard questions.
