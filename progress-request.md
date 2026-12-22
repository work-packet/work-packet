# Request: show progress for IVPM custom sources (p4_mkwa, git_mkwa, p4) on the new-packet monitor

**Repo:** `~/nb/projects/2026/flow/amd-work-packet/amd-work-packet/packages/work-packet`
**Files:** `src/work_packet/progress.py`, `src/work_packet/setup.py`, `src/work_packet/dash/new.js`, `src/work_packet/cli.py` (the CLI progress display), `tests/test_progress.py`

## Problem

When a packet's dependencies include IVPM custom source types from the ivpmx extension, such as `p4_mkwa`, the board's create-progress view shows no progress for them. Built-in `git` packages get a progress bar on their package row, from git's own `Receiving objects: NN% (a/b)` lines. Custom sources can run for many minutes with no sign of life.

## Background: what IVPM prints

When stdout is not a terminal, IVPM uses `TranscriptUpdateTUI` (`ivpm/update_tui.py`). Custom sources report progress as task events scoped to a package. At `-v`, a p4_mkwa package prints:

```
>> mypkg (p4_mkwa)
>> [p4_mkwa] (mypkg)
   [mypkg] Reading CDB
   [mypkg] Creating client
   [mypkg] Syncing files
   [mypkg] Syncing files 25% (0h0m5s left) (25/100)
   [mypkg] Syncing files 50% (0h0m5s left) (50/100)
   [mypkg] Complete
<< mypkg (312.4s)
```

How this output behaves:

- At verbosity 0, IVPM drops every package-scoped task line. Only `>> mypkg (p4_mkwa)` and `<< mypkg (…)` are printed.
- IVPM never prints a closing `<< [p4_mkwa]` for a package-scoped task. The package's `<< mypkg` line is the only end marker.
- The task name is the source type (`p4_mkwa`, `git_mkwa`, `p4`), so it is not unique. The package name is in the parentheses on the start line and in the `[pkg]` tag on each progress line.
- Step lines end in `(a/b)`, where b is often 100. Lines without `(a/b)` are phase messages.

## Defects to fix

1. **`ivpm clone` runs without `-v`** (`setup.ivpm_clone`, around line 860). `ivpm_update` already passes `-v` when `on_line` is set (line 913). Do the same for `ivpm_clone`, or the custom-source lines never appear.

2. **Package-scoped tasks are named by type** (`IvpmTranscript._pkgtask_start`, line 273). Two p4_mkwa packages running in parallel overwrite each other's task. Name them per package, for example by keying on `(task, pkg)` or using `"p4_mkwa:mypkg"`.

3. **`_step` ignores the `[pkg]` tag** (line 309). It credits the step to whichever running task started last (`_active_task`). When the line has a `[pkg]` tag, credit it to that package's task. `_indented` (line 316) has the same issue: a tagged phase message should update that package's task message rather than become a loose `detail` event. Keeping the `detail` event as well is fine.

4. **Package-scoped tasks never finish.** In `_pkg_end` and `_pkg_error` (line 295 onwards), close any running task whose `pkg` is that package, giving it the package's state and duration.

5. **The package row has no bar.** `new.js` draws a package's bar only from `git` events (`st.git[step + "|" + pkg]`), and the CLI display in `cli.py` around line 231 likewise only shows `git` events. When a step line `[pkg] msg (a/b)` arrives, make that progress visible on the package's row. Pick one:
   - **(a)** Also emit `{"k": "git", "pkg": pkg, "phase": msg, "pct": a*100//b, "cur": a, "total": b}`. This is the smallest change; it reuses the existing rendering in both `new.js` and `cli.py`.
   - **(b)** Add a separate event kind (for example `pkgprog`) and render it the same way in `new.js` and `cli.py`. This is cleaner, but the event list in the `progress.py` docstring must then be updated too.

   Whichever you choose, the package row should stop showing its progress once the package finishes. It already stops for git, because the bar only shows while `p.state === "run"`.

## Out of scope

Don't change IVPM itself (its transcript format and verbosity rules). The ivpmx runners will be fixed separately to copy raw subprocess output to the terminal when output isn't suppressed. That output will look like `Progress: NN% … Left\r`, and the monitor doesn't need to parse it.

## Tests (`tests/test_progress.py`)

Feed `IvpmTranscript` the transcript above and assert that:

- The progress lines produce progress for `mypkg`, with at/total and a percentage, and it is shown on the `mypkg` package row.
- The `p4_mkwa` task for `mypkg` is `ok` after `<< mypkg (312.4s)`, with `secs` set.
- Two p4_mkwa packages interleaved (`[a] … (10/100)`, `[b] … (40/100)`) don't collide, and each line goes to the right package.
- A `[venv]` root task started while a p4_mkwa task is running still gets its own untagged `(a/b)` lines, and tagged lines still go to their package.
- `ivpm_clone` passes `-v` when given `on_line`.
- Existing git progress behaviour is unchanged.

