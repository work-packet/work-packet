# Request a shared harness environment hook for Studio and scheduled steps

Please give site plugins one hook for preparing the child process environment
when work-packet launches a harness from either a scheduled step or Studio
chat. A user who configures gateway credentials once should be able to use
Claude from either entry point, including after a board restart.

## Current behavior

At upstream commit `23a33ba`, both launch paths inherit the parent environment
and apply the Claude harness settings, including `env_file`. They differ in
what happens next.

- For a scheduled step, `src/work_packet/executor.py` calls `hooks.start()`
  after applying `h.env(spec)`. A site plugin can supply credentials at that
  point.
- For Studio chat, `src/work_packet/dash/agent.py` applies `_studio_env()`
  and launches Claude directly. Both paths pass `--setting-sources ""` to
  Claude, so its personal settings file does not supply the missing values.

At AMD, `ANTHROPIC_CUSTOM_HEADERS` can contain several newline-separated
headers used for gateway authentication. The one-line-per-value `env_file`
format cannot represent that value. AMD setup stores it in a private file,
and the AMD step hook reads it at launch. If the board starts without those
headers in its own environment, a scheduled step can authenticate while a
Studio request using the same gateway can be rejected. Exporting the headers
before starting `wpk serve` works around the gap for that board process.

## Requested behavior

Invoke enabled site plugins with the harness name and the environment
prepared for the child, after applying the harness configuration and before
launch. Give each launch its own environment so plugin changes stay scoped
to that child. On the executor path, prepare this environment before the
existing step-start hooks. Studio should be able to use the shared hook
before it has a step number.

AMD would move its private-file credential loader to the shared hook and
keep packet and step telemetry in its existing step hook. Upstream would
own the launch hook and document when it runs. The site plugin would own
the credential names, storage format and file permissions.

## Acceptance test

1. Start the executor and the board with a synthetic credential variable
   absent from their parent environments. Configure an ordinary single-line
   harness setting through `env_file`.
2. Register a test site plugin that reads a synthetic two-line value from
   a private fixture file and adds it to the child environment.
3. Run a scheduled Claude step and send a Studio chat message through the
   board. Use a fake Claude executable that checks the ordinary setting and
   compares the credential exactly, including its embedded newline. Have
   the fake report only pass or fail.
4. Verify that the parent environments still omit the variable, that logs
   and recorded metadata omit the sentinel value, and that the existing
   step hook receives its normal step context only on the scheduled path.

