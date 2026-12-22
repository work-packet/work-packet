# Refusals and errors in the dash: findings and proposal

Status: investigation, 2026-11-12. Nothing here is implemented yet.

## What set it off

On the focus brief, the nextpnr proposed run was ticked and Go pressed. Nothing appeared to happen.

The call chain was `brief_run` (`dash/app.py:1354`), then `brief.launch` (`brief.py:431`), then
`actions.continue_`, then `executor.admin("continue")`. The last step refused with USAGE:
"uncommitted changes in work/…". The changes were untracked skill links that `ivpm update` had installed into
`.agents/`, `.claude/` and `.cursor/` when the packet was set up. That cause is fixed for the
packet by entries in its `.git/info/exclude`. The general fix is `workspace.agent_links`, which is
in the working tree but unfinished.

The refusal did reach the page, as a red `?msg=` flash. It was easy to miss, and nothing kept it.

## How outcomes are reported today

- **One mechanism.** About 90 POST handlers end in `back()` (`app.py:1052`). It makes a 303 redirect to
  `?msg=…&ok=0|1`, which `base.html:277` renders as a `.flash` at the top of `<main>`.
  The page loads scrolled to the top. On the brief, "Proposed runs" is below "Decide", so the button is
  well below the flash. Few handlers add a `#fragment`.
- **One shot.** The flash survives a reload or a live refresh, because it is in the URL. It is gone after any
  navigation.
- **Mixed results look like success.** `brief_run` returns OK when any run in the batch was handed off. Failures
  for the other runs then appear inside a green flash.
- **The edit is lost.** On a refusal, the instruction the user edited (`text.N`) is thrown
  away, and the row looks untouched.
- **Nothing is saved.** No journal record type exists for a refused admin (`schema.JOURNAL_TYPES`).
  `events.jsonl` (`sched/events.py`) records scheduler events only. "Needs you" (`data.overview`) has no
  item for a failed action of yours. Attention items are derived, not stored.
- **No pre-flight on the brief.** `brief.live_rows` sets `can` from root state only (`brief.py:423`).
  Compose already pre-flights a dirty tree and offers "Commit as WIP" or Split
  (`data.py:1701`, `compose.html:71`). `briefagent.py:274` already collects the "uncommitted"
  data.
- **Background failures only reach the server log.** These are:
  - the runner's watch loop (brief build, notify pass, reviews, learn, watch polls, PR sync),
    in `dash/runner.py:195`
  - the sessions loop (`:153`)
  - a runner crash (`:137`, `log.exception` only, with no banner)
  - IDE adopt (`server.py:602`)
- **JS swallows some errors.** Drag-and-drop on the board does `.catch(() => location.reload())`
  (`board.js:95`). The live refresh catches and ignores errors.

Existing design that applies: `docs/collaboration.md` §4.3, "Attention: a typed inbox". Its
*failure* type covers "FAILED; job failed; hook or guard tripped", and items close when the
cause clears. W4 (`:399`) covers the hand-off pre-flight. `docs/agent-dispatch.md:286` says a
refusal "goes in the journal and on the page".

## Proposal

The fixes are ordered by value for the effort.

1. **Record refusals where the action was aimed.**
   - Add a journal record type `refused`: `{op, by, code, msg, from_state, source}`. Here
     `source` is `brief` / `compose` / `board` / `inbox`.
   - `executor.admin` appends it on every non-OK return after the status loads. A LEASED refusal
     still records it, without the lease.
   - The packet page and the card then show "last attempt refused: …" until a later handoff
     or admin succeeds.
   - This fits the "dashboard is central" rule: the history keeps the attempt.
2. **Mark the brief row.**
   - On a non-OK outcome, `brief.launch` stores `r["refused"] = {t, by, msg, instruction}`.
   - `brief.html` shows it inline on the row, in red, with the user's edited text kept in the textarea.
   - A partial batch gets a mixed flash (`ok=0` when anything failed).
3. **Put refusals in "Needs you".**
   - Add a `refused` kind in `data.overview`, modelled on the unseen failed `job` item (`jobs.items`). It is
     open until the packet is next handed off successfully, or dismissed.
   - This is the persistent place to see a refusal you missed.
4. **Pre-flight on the brief.**
   - Use `workspace.dirty` (with the agent-links fix) when computing `can`.
   - Show the reason before Go: "uncommitted: work/x (3)", with the compose page's
     "Commit as WIP" choice or a link to compose.
   - This prevents most dirty-tree refusals in the first place.
5. **Make the flash harder to miss.**
   - `back()` takes the form's anchor, so the redirect lands on `#runs` (and similar) and the flash is
     repeated next to the form.
   - Alternatively, a refusal flash could be fixed in place (sticky) until dismissed.
6. **Background failures.**
   - The runner's passes record their last error per pass (for example in `server.json` or a small
     state file).
   - The overview shows a "trouble" banner for a dead runner or a failing pass. This uses the same
     visual slot as `backend_down` (`sched.html:78`).
7. **JS.** Board drag and drop shows the failed response instead of reloading silently.

Recommended first cut: 1 and 2, plus the `ok=0` fix for mixed batches. Together they answer
"why didn't it start?" from both the brief and the packet. Item 3 makes refusals hard to miss, and
item 4 removes the most common cause.
