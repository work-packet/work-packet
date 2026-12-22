# Prompt intake and task templates (proposal)

Draft 2, 2026-11-19 (YAML spec + Jinja2 prompt). Status: **T1, T2 built
(2026-11-19); the rest proposed** (§6). Builds on `docs/agent-dispatch.md` (batch dispatch, `[[repo]]`, `[deliver]`) and
`docs/starters-v1.md` (recipes, starters).

## 1. The idea

Queue work by typing what you want, not by filling in the New packet form:

> Create a packet from github.com/me/foo; load pyhdl-if via ivpm; add a
> SystemVerilog backend for the register model; commit and push.

wpk turns that into a packet, sets it up and starts it. The second step is
**templates**: named shapes for work that recurs ("fix an issue", "add a
regression test", "bump a dependency"), so a prompt like

> regress-test @verilator issue 5123

fills in a known recipe instead of being worked out from scratch each time.

## 2. What exists, and what is missing

| Part of the prompt | Handled today by |
|---|---|
| "a packet from <git url>" | `wpk start clone clone=<url>\|@name`, `--recipes` for a batch |
| "load <packages> via ivpm" | `ivpm` is the default clone tool (`starters/__init__.py:350`) and sets up the repo's own `ivpm.yaml`; *extra* packages are an instruction in the objective (or a command in a template's `[setup]`, §4). wpk never learns about `packages/` itself |
| "create <X>" | the objective, which becomes `prompt.md` |
| "commit and push" | `[deliver] push`, optional `gate`; the executor pushes, the step is not allowed to (`agent-dispatch.md` §5.4, D5) |
| prose to recipe | the `wpk-dispatch` skill, **only from inside a Claude session** |
| a reusable shape of work | partly: `from=<project>` copies another packet's limits, permissions, inputs and smoke tests; starters are Python plugins |

Missing:

1. **A way in without a session**: a box on the board, `wpk queue "<prompt>"`,
   an Inbox item promoted to a packet.
2. **An intake agent** that turns the prompt into a recipe, outside a session.
3. **Templates as data**: shapes of work you write in a file, not as Python code.

## 3. Prompt intake

### 3.1 Where prompts come from

- `wpk queue "<prompt>" [--board B] [--go | --preview]` (also `-` for stdin).
- A **Queue** box on each board's page (and on the overview, which uses `main`).
- An Inbox item: "Make a packet" on the item runs intake with its text.
- Later: the phone (ntfy reply), a forge comment (`/wpk …`), a routine.

All of these make one **intake request**: `{text, board, by, at, source}`.

### 3.2 The intake agent

Small and bounded, built like `briefagent.py`: a cheap model, a budget cap, a
timeout, and JSON in/out that is validated. Its input:

- the prompt;
- `wpk context --board B --json` (your notes and the board's notes);
- `wpk repos --json` (the `[[repo]]` registry);
- the templates visible on the board (§4), with their parameters.

Its output is **one of**:

- `{"recipes": [...]}`: one or more recipes (`--recipes` format), each either
  `{"template": name, params…}` or a plain starter item;
- `{"question": "...", "choices": [...]}`: it can't tell (which fork? which
  board?). This becomes a question on the board, like any other; the answer
  runs intake again with the prompt plus the answer;
- `{"refuse": "..."}`: not a packet (e.g. a question about the board).

**The intake agent does not plan the work.** It extracts only what must be
known *before* a step runs: the repo and ref, the branch, the board, the
name, delivery and gate, the template and its parameters. Everything else
("load these packages, add a backend") goes into the objective word for word,
and the packet's first step works it out. This keeps intake cheap and its
mistakes easy to see.

Then wpk runs `starters` `check` → `preview` exactly as `wpk start --recipes
--dry-run` does. A recipe that doesn't pass is returned to the agent once with
the refusal, and after that it is a question for you.

### 3.3 Preview or run straight away

- Default: a **preview card** on the board: name, repo@ref → branch,
  template, delivery and gate, the objective, and *the original prompt*.
  Buttons: Start, Hold for setup, Edit (opens New packet pre-filled), Discard.
- `--go`, or a board whose autonomy allows it (`wpk autonomy`): it starts
  without asking. **Delivery to a remote** (push, PR) still needs a gate or the
  board's say-so, because it is the one outward-facing act.

### 3.4 Record

`[origin] kind = "prompt"`, `by = user | packet:<wpid>`, `text = <the prompt>`,
`template = <name>` if one was used. The packet page shows "queued from a
prompt" with the text, so you can always see why a packet exists.

## 4. Templates

### 4.1 What a template is

A named, parameterised recipe plus the setup and instructions that go with
it. It is **data**, not code, so you, an agent, or a board can write one.
Starters stay as the Python layer for new *sources* (issues, CI runs); a
template *uses* a starter.

**Format: a YAML spec and a Jinja2 prompt.** One file, `<name>.wpt.md`: YAML
front matter (the spec) and a Markdown body (the prompt, a Jinja2 template).
This is the same shape as a card (`<name>.wp.md`, read by `frontmatter.py`),
and YAML is what ivpm (`ivpm.yaml`) and DV Flow (`flow.yaml`) users already
write. A long prompt may live in its own file instead (`prompt: regress.md.j2`,
next to the spec).

```markdown
---
name: regress-test
title: Reproduce a bug as a regression test, then fix it
starter: clone                         # or issue, ci, folder
board: verilator                       # optional: only offered there

params:
  issue: {kind: issue, required: true, help: issue number or URL}   # asked: no default
  fix:   {kind: bool, default: true, ask: true, help: also fix it, or only reproduce}
  repo:  {kind: repo, default: "@verilator"}                      # under "More"

recipe:
  clone:  "{{ repo }}"
  branch: "wpk/issue-{{ issue }}"
  name:   "{{ repo.name }}-issue-{{ issue }}"
  model:  sonnet
  from:   verilator-base               # copy limits, permissions, smoke tests

setup:                                 # commands run after the clone, before the first step
  run: [make -C test_regress prep]     # opaque to wpk; dependencies stay ivpm's job

deliver:
  do:   draft-pr
  gate: "make -C test_regress t/t_issue_{{ issue }}.py"

inputs:
  issue: "issue:{{ repo }}#{{ issue }}"   # fetched into state/ (as the issue starter does)
---
Reproduce issue #{{ issue }} as a test in `test_regress/` that fails on the
current code. Commit the test on its own.
{% if fix %}
Then fix the bug so the test passes, and run the full `test_regress` suite
before you finish.
{% endif %}

Done means: the test is committed, {% if fix %}it passes, {% endif %}and
the report says what the cause was.
```

**Rendering.** Jinja2 renders the body (the objective) and every string value
in `recipe`, `setup`, `deliver` and `inputs`, so there is one placeholder
syntax throughout. In this order:

1. Parse the YAML (the `frontmatter.py` loader; times stay strings).
2. Check and coerce the parameters against `params` (kind, required,
   default); an unknown parameter is refused.
3. Render with a `jinja2.sandbox.SandboxedEnvironment` and `StrictUndefined`:
   a misspelt `{{ isue }}` is a refusal naming the file and line, never an
   empty string in a prompt. `autoescape` is off (it's Markdown, not HTML);
   `trim_blocks` and `lstrip_blocks` are on, so `{% if %}` lines leave no gaps.
4. The result is an ordinary recipe and goes through starters `check` →
   `preview` → `make` as today.

**Context.** The parameters, plus `board`, `date`, `user`, and for a `repo`
parameter an object (`repo.url`, `repo.name`, `repo.ref`, from `[[repo]]`)
that renders as its value. No filters or globals of our own in v1. Jinja's
own (`default`, `join`, `lower`, ...) are enough.

**Sharing pieces.** `{% include "verilator/_done.md" %}` and
`{% extends %}` resolve against the same template search path (§4.2), so a
board can keep a common "how to test, what done means" block in one place.

**Dependency.** `jinja2` moves from the `dash` extra to the core
dependencies. It's small and pure Python, and the dash already needs it.

### 4.2 Where templates live

Same layering as notes and `[[repo]]` (board wins over global by name):

- global: `$WPK_HOME/templates/<name>.wpt.md`
- board: `$WPK_HOME/boards/<board>/templates/<name>.wpt.md`
- **repo-carried**: `.wpk/templates/<name>.wpt.md` in a repo listed in `[[repo]]`.
  This lets a project ship its own "add a test" shape. It is read from the
  clone after the clone is made, so only the parameters it declares can be
  asked for before that. (A later step; see §6.)

### 4.3 Using one: pick, answer, go

The main way in is **New from template**: pick a template, answer a few
questions, and the packet is made and started on the rendered prompt. The
same flow on each surface:

1. **Pick.** The board's templates first, then the global ones, the ones you
   used most recently at the top, with a search box. Each shows its title and
   what it asks for.
2. **Answer the key parameters.** Only these are asked: parameters that are
   `required` with no default, and those marked `ask: true`. The rest sit under
   **More**, already filled in with their defaults. Parameters are asked in the
   order they are declared. A default may refer to an earlier answer
   (`branch: {default: "wpk/issue-{{ issue }}"}`). Each `kind` has its own
   input: `repo` and `issue` search (`@repos` first, then the forges, as the
   clone starter does), `bool` is a toggle, `choice` a list (`choices: [...]`),
   `text` and `textarea`. The values you gave last time for a template are
   offered again.
3. **Review.** One line says what will happen (`clone @verilator → branch
   wpk/issue-5123 · draft PR when done, if t_issue_5123 passes`), and below it
   is the rendered prompt. You can edit the prompt here; the edit applies to
   this packet only, and `[origin]` records that it was edited.
4. **Go.** Start (the default) or Hold for setup. The packet is made, the
   rendered prompt becomes its first instruction, wpkd is woken, and you land
   on the packet's page and see it working.

Surfaces:

- **Dash:** a "New from template" button on each board and on the overview
  (and the templates also appear in New packet next to the starters).
- **CLI:** `wpk start regress-test` on a terminal asks for the missing key
  parameters one at a time, shows the review, and asks before it starts.
  `wpk start` with no starter offers the pick list. With every key parameter
  given (`wpk start regress-test issue=5123 --go`), or with no terminal, it
  asks nothing; a missing one is a refusal that names it.
- **From a Claude session:** the `wpk-dispatch` skill reads `wpk template show
  <name> --json`, asks the key parameters with its own question tool, and calls
  `wpk start <name> k=v … --go`.
- **Prompt:** "regress-test 5123" needs no model: a prompt that starts with a
  template name and gives `key=value` or positional parameters (key parameters
  in order) is parsed directly, and anything missing is asked as in step 2.
  Free prose goes to the intake agent, which picks a template if one fits and
  fills in what it can; you then see the same steps 2 and 3.
- **Batch:** `--recipes` items may be `{"template": "regress-test", "issue": 5123}`.

### 4.4 Making templates

- `wpk template new <name> --from <project>`: write a template from a packet
  that went well (its recipe, setup, delivery and first objective, with the
  values you choose turned into parameters).
- "Save as template" on a finished packet's page does the same.
- The intake agent can **suggest** one: after the same kind of prompt has been
  queued three times, it proposes a template (as an Inbox item; you accept it).

### 4.5 Starter set

Ship a few general ones as examples in `starters/templates/`, not as
behaviour: `fix-issue`, `regress-test`, `bump-dep` (update a package and get
CI green), `review-pr` (a PR's branch, read-only, a report, no delivery),
`investigate` (a hold-for-setup packet with the question as the objective).

## 5. Decisions and open questions

1. ~~`[setup]`~~ Decided (2026-11-19): yes, with these conditions.
   - **It runs where the steps run**, as the packet's first job (same job
     and log handling as `wpk run`), not inside `wpk start`. Packets can run
     on a farm host or another machine, so setup must run there too.
   - **A failure holds the packet**: setup failed, the log tail on the card,
     and Retry / Edit / Start anyway. The agent is never started on a tree
     that is only half set up.
   - **Commands are opaque.** wpk runs them and nothing more; dependencies stay
     ivpm's job (`ivpm update` is a setup command like any other).
   - **Trust.** Global and board templates are yours. A repo-carried
     template's `setup` (I8) is code from a clone. It runs only for repos in
     `[[repo]]`, and the first time a repo's template runs, the review step
     shows the commands and asks.
2. ~~Multi-step templates.~~ Decided (2026-11-19): v1 carries the first
   instruction only. A plan (several steps or child packets) comes later and
   fits `plan-tree.md`.
3. ~~The template language.~~ Decided (2026-11-19): YAML spec, Jinja2
   prompt, sandboxed and strict (§4.1).
4. **Who may queue.** With collaboration (`collaboration.md`), prompts from
   other people or from forge comments need the same custody rules as requests
   (`delegation.md`).

## 6. Plan and status

`[x]` built and tested, `[~]` partly built, `[ ]` not started.

**T — templates (first: it is useful without intake, and intake builds on it).
T1–T3b are the first usable cut: pick a template, answer, go.**
- [x] T1 `.wpt.md` format (YAML front matter, Jinja2 body or `prompt:` file)
      and loader (global, board); `wpk template list|show|check`; refusals
      name the file and line. `jinja2` into the core dependencies.
      *Built 2026-11-19*: `src/work_packet/templates.py`, `cmd_template` in
      `cli.py`, `tests/test_templates.py`. `check` covers: unknown keys, the
      name matching the file, the starter and the recipe keys it takes (and
      its required fields), parameter kinds/defaults/choices, setup/deliver/
      inputs shapes, Jinja syntax everywhere, and `{{ names }}` that are not
      parameters (a default may use only the parameters before it). A
      template whose `board:` is another board is not offered elsewhere.
      For T2: a required starter field may be given by a parameter of the
      same name instead of `recipe:`; rendering must pass it through.
- [x] T2 Check parameters, render with the sandboxed, strict Jinja2 env
      (body and spec strings), include/extends on the search path;
      `wpk start <template> k=v`; `--recipes` items with `"template"`;
      `[origin] template`.
      *Built 2026-11-19*: `templates.answers` / `templates.recipe`; the CLI in
      `cmd_start` (`_from_template`, `_batch_item`), `wpk start --list` lists
      the templates. Answers are coerced by kind (`bool` yes/no, `int` takes
      `#12`, `choice` checked); every missing key parameter is named at once;
      an unknown one is refused; a template with check errors is refused. A
      `repo` parameter renders as given, with `.name/.url/.ref` from `[[repo]]`.
      A parameter named for a starter field fills it. The common starter
      values (`name dir board from model harness hold deliver gate inputs`)
      override the template's when they are not its parameters. Includes
      resolve in the template's own dir, its board's, then the global one.
      Starter names win over template names (`check` warns of a clash). The
      preview says "from template X".
- [~] T3 New from template on the dash: pick, key parameters (More for the
      rest), review with the editable rendered prompt, Start/Hold, land on
      the packet. Last values remembered per template.
      Built 2026-12-05 (docs/dash-tasks.md §3.1): a Templates row on New
      packet, each template offered as a starter; every parameter asked,
      required ones marked; preview with the editable prompt; the usual
      "How do you want to start?". Left: More for the non-key parameters,
      recent-first order and search in the pick list, last values remembered,
      a "New from template" button on the board and overview.
- [ ] T3a `wpk start <template>` asks on a terminal; `wpk start` with no
      starter offers the pick list; with no terminal, a missing key parameter
      is a refusal.
- [ ] T3b `wpk-dispatch` skill: templates, key parameters asked in the session.
- [~] T4 `[deliver]` and `[inputs]` from a template: built with T2 (inputs as
      text). Left: inputs fetched from a source (`issue:{{ repo }}#{{ issue }}`).
- [ ] T5 `[setup]`: first job where steps run; failure holds the packet
      with the log tail and Retry / Edit / Start anyway (§5.1).
- [ ] T6 `wpk template new --from <project>`; "Save as template".
- [ ] T7 Example templates (§4.5).

**I — prompt intake**
- [ ] I1 Intake request store and `wpk queue "<prompt>"` with `--preview`/`--go`.
- [ ] I2 Fast path: a prompt that starts with a template name is parsed with no model.
- [ ] I3 Intake agent (bounded, validated JSON; context, repos, templates);
      one retry on a refusal, then a question.
- [ ] I4 Preview card on the board; Start / Hold / Edit / Discard.
- [ ] I5 Queue box on board and overview; "Make a packet" on Inbox items.
- [ ] I6 Autonomy: start without preview where the board allows it;
      delivery still gated.
- [ ] I7 Template suggestions from repeated prompts.
- [ ] I8 Repo-carried templates (`.wpk/templates/`); `setup` only for
      `[[repo]]` repos, asked the first time (§5.1).
