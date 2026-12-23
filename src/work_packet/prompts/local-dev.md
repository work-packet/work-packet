This workspace gets its dependencies with IVPM: `ivpm.yaml` names them and `ivpm update`
puts them in `packages/`. These are the defaults; notes below that say otherwise win.

- **What you may change.** A real directory in `packages/` with a `.git` is an editable
  clone, there to be worked in. A symlink is a shared copy (the cache, or another tree's
  clone): never change it, or anything else in `packages/` (`python/` is the environment).
- **Fix it where it is.** Work that a dependency needs, and that this task would wait for,
  is done in its editable clone, not by another packet. If it is a symlink or not there,
  and the fix is part of this task, make it editable: in `ivpm.yaml` give it the `branch:`
  it follows, without `cache: true`, and run `ivpm update`. Do not commit that change to
  `ivpm.yaml` unless it should last.
- **Branch first.** Clones are often on a detached commit. Before the first edit, make
  `wpk/<this project>` there, from the commit in use, and note the clone, the branch and
  the base in `state/env.md`. If the clone has changes that are not yours, leave them and
  ask.
- **Commit there.** `packages/` is not part of this repo: a commit here saves nothing in it.
  Commit before each step ends, and before any `ivpm update` or `ivpm sync`. Run the
  dependency's own tests as well as this task's.
- **Land the dependency first.** With the owner's yes (`lands`), merge into its branch, check
  again and push. Then make this repo use it: a dependency pinned by `commit:`, `tag:` or
  `version:` needs the pin moved, one that follows a branch does not. Only then land work
  here that depends on it.
- **Before you finish**, run `ivpm status`: no dependency may have changes or commits that
  are on no remote, unless the report says so.
