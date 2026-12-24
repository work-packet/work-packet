# Starting steps by the room SLURM has

Asked 2026-12-22: p5810 sat idle while a step waited, because
`max_concurrent = 4` caps steps across all hosts. Design: docs/scheduler.md §5.6.

## Status

- [x] `~/.wpk/config.toml`: `max_concurrent` 4 -> 8, live
  (backup: `config.toml.bak.20261222-maxconc`)
- [x] `sched/capacity.py`, the SLURM probe, gates, queue view, docs
- [x] Tests: 28 new in `tests/test_sched_capacity.py`; full suite run 2026-12-22 (see below)
- [x] Committed as a10dc78; installed into `/packets/opt/wpk-venv`; wpkd restarted 2026-12-22 19:33 UTC
- [x] `[sched] jobs = "auto"` set, ceiling `max_concurrent = 8`
- [ ] See the first live reading (`~/.wpk/sched/capacity.json`): nothing was due at the switch

## Test notes

Full suite, 6 shards in parallel: 1851 passed, 4 failed, none in the scheduler tests.
- `test_ledger::test_a_reply_is_counted_once_...`: fails the same way on clean HEAD.
- `test_ide_mtls::test_proxy_to_a_job_over_mtls`: intermittent; also failed on clean HEAD.
- `test_ide_mtls::test_local_dir_skips_nfs_and_long_paths`: the long `--basetemp` used
  for the shards; passes without it.
- `test_setup_tui::test_wizard_end_to_end`: timed out under the parallel load; passes alone.

Read-only probe of the real cluster (18:50 UTC): room for 11 more c2, 2 on a9550 and 9 on p5810.
