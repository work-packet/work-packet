# Interactive sessions on the Cost tab and Statistics

Source request (2026-11-10): "Capture token usage from interactive Claude/Codex
sessions inside a live VS Code (work-packet-managed) session. I want to see it on
the Cost tab and under Statistics. Seeing the sum of token costs in runner and
live sessions is critical."

This is a slice of `docs/token-ledger.md` (the full design: every transcript on the
machine, hourly SQLite ledger, attribution rules 1–6). This slice covers the sessions
wpk already binds to a packet: the VS Code collector, and the hooks for desktop VS Code
and terminals. It stores what the views need durably, prices it, and puts it beside the
runner's cost.

This file is the tracking document. Update **Status** as each step lands.

## Status

| Step | What | State |
|---|---|---|
| S1 | Per-hour, per-model usage in the session scan state (Claude by reply, Codex by snapshot delta), re-scan for old states | done 2026-11-10 |
| S2 | Durable usage store: `$WPK_HOME/usage/sessions/<harness>-<sid>.json`, written with the session record, never pruned with it | done 2026-11-10 |
| S3 | Model prices: built-in `prices.toml` (per model glob, 5m and 1h cache writes), `[prices]` in config.toml overrides; `cost.session_usd` | done 2026-11-10 |
| S4 | Views: runner + sessions on the project Cost tab and Statistics (summary, per-day, per-project, per-task), "est." for priced figures; fix the Overview "Spend today" | done 2026-11-10 |
| S5 | Tests and docs (`docs/token-dashboard.md`, `docs/vscode-plan.md` §4.5) | done 2026-11-10 |

## 1. Today (found 2026-11-10)

- **Cost tab** (`/p/<project>/cost`, `tokens.project`) and **Statistics** (`/stats`,
  `tokens.board`) read runner steps only (`meta.json`, through `stats.collect`).
- **Session records** (`ide/sessions/<harness>-<sid>.json`) keep one lifetime `usage`
  total. Nothing says when the tokens were spent. Records are pruned after 30 days.
- **No prices.** No profile has a `price`. Runner cost is Claude Code's own
  `total_cost_usd` (basis `harness`). Session tokens can't become dollars.
- **Overview "Spend today"** adds a session's whole lifetime total if it was active today
  (`data.session_spend`).
- On this machine: 27 Claude session records, 21 attributed to a packet, no Codex.

## 2. Design

### S1: when the tokens were spent

The scan state (`ide_sessions.scan`, per file, persisted in `.cur`) gains `hours`:
`{"<hour epoch>": {"<model>": {usage keys}}}`. Invariant: the sum over `hours` equals
`usage`.

- **Claude:** each reply's usage goes to the hour of its `timestamp` and its
  `message.model`. A revision of the same `message.id` replaces the old figures in the
  same bucket. The dedupe window (`_recent`, `_folded`) keeps the hour and model with
  each reply.
- **Codex:** usage snapshots are cumulative. The difference from the previous snapshot
  goes to the hour of the event and the session's current model.
- **Cache writes by TTL:** Claude's `usage.cache_creation.ephemeral_1h_input_tokens` is
  kept as `cache_creation_1h_input_tokens`, so a 1-hour write is priced at 2× rather
  than 1.25×.
- **Old states** without `hours` are re-read from the start of the file once, so the
  27 existing sessions get their history (the transcripts are still on disk).

### S2: a store that outlives the session list

`usage/sessions/<harness>-<sid>.json` holds the harness, session, source
(`interactive`), client, project, wpid, attribution and `hours`. It is rewritten
whenever the session record is (`Collector._store`, `hook_pass`). Pruning `ide/sessions`
leaves it alone, so the Cost tab keeps history.

It uses per-session JSON rather than the SQLite ledger of token-ledger.md §3. The
writers include the IDE job on an exec host, writing through a shared `$WPK_HOME`, and
SQLite over NFS is unsafe, while one atomic file per session is safe. It can become the
ledger's input later.

Runner step sessions never reach it: the collector already skips them (`step_sessions`),
and the hooks skip `WPK_STEP`.

### S3: prices

- A built-in `src/work_packet/prices.toml`: per model glob, USD per million tokens, for
  `input`, `output`, `cache_write` (5 min), `cache_write_1h` and `cache_read`. Defaults
  are Anthropic's first-party list prices (from the claude-api reference, 2026-11-10).
- `[prices."<glob>"]` in config.toml overrides them, for a gateway's negotiated rates or
  for Codex models (no built-in default, so Codex shows tokens and "unpriced" until set).
- Only sessions use these. Runner steps keep their basis (plugin, profile price,
  harness), so their figures don't change.
- Session dollars are labelled **est.**

### S4: what the pages show

- **Cost tab:** "Spend: runner and your sessions" gives runner, sessions (est.) and
  total, over 14 days and all time, plus a "Spend per day" chart stacked by source. The
  token charts stay runner-only. "By task" gains Sessions and Total columns. A "Your
  sessions" table lists each session: harness, client, task, model, tokens, est. cost,
  last active.
- **Statistics:** the same total in the summary. The per-project and per-board tables
  gain Sessions and Total. "Spend per day" stacks sessions on the runner.
- **Overview "Spend today":** the session part comes from the store's hours, today only.
- Day boundaries are local days, as for steps.

## 3. Open points

- A gateway price differs from the list price. Override with `[prices]`; a plugin hook
  (`work_packet.cost`) for sessions can come later.
- Sessions wpk never binds (a terminal outside any packet) stay out. That is
  token-ledger.md's job.

## Notes

- 2026-11-10: plan written.
- 2026-11-10: S1–S5 implemented, not committed.
  - New: `session_usage.py`, `prices.toml`, `tests/test_session_cost.py`.
  - Changed: `ide_sessions.py` (`hours` in the scan state, `hour_of`, `add_hours`,
    `backfill_usage`, `write` feeds the store), `cost.py` (`price_tables`,
    `model_price`, `session_usd`), `schema.py` (`[prices]`), `dash/tokens.py`
    (`session_buckets`, `spend_split`, `session_rows`; `project` and `board` take
    sessions), `dash/data.py` (`session_spend` counts only today), `dash/app.py`,
    `dash/runner.py` (backfill at start), and the templates `_tokens.html`,
    `project_cost.html` and `stats.html`.
  - Also added: a one-time backfill at board start, for sessions recorded before
    tokens had times. It reads their transcripts again (27 sessions in 0.6 s here).
  - Trial on this machine's records (a copy): about $316 of sessions at list prices,
    all Opus 5.5. $129 of it has no packet (the 6 unattributed records).
  - In 5 of 27 sessions the transcript kept growing after the collector stopped
    updating the record, so the backfilled hours exceed the record's total. Such a
    session (one resumed outside its launch, say) isn't collected after that. That
    is token-ledger.md's job (a walker over every transcript).
- Next: look at the pages live after a board restart. Then:
  - attribute the unattributed sessions (token-ledger.md rule 5: cwd inside a
    packet);
  - a `work_packet.cost` hook for session prices;
  - `wpk stats --sessions`.
