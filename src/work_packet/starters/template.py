"""A task template offered where starters are: the dash's New packet page
(docs/dash-tasks.md §3.1).

A template already renders to an ordinary recipe (``templates.recipe``), so it
is wrapped as a starter: its parameters are the fields, and the page, its
preview, search and background Create work as they do for any starter. It is
never registered; ``starter_of`` makes one for ``template:<name>``.
"""

from .. import registry, templates
from . import COMMON, TAIL, Field, StartError, Starter

PREFIX = "template:"


def _label(n, d):
    return d.get("label") or n.replace("_", " ").replace("-", " ").capitalize()


def _field(n, d):
    kind = d.get("kind", "text")
    dv = d.get("default")
    # A default may use the parameters before it (``wpk/onboard-{{ ip }}``): it is
    # rendered when the recipe is made, so it is shown, not filled in.
    ph = "" if dv is None or kind == "bool" else str(dv)
    return Field(n, _label(n, d), kind if kind in templates.KINDS else "text",
                 required=bool(d.get("required")) and "default" not in d,
                 help=d.get("help") or "", placeholder=ph,
                 choices=[str(c) for c in d.get("choices") or ()], default=dv)


class TemplateStarter(Starter):
    """Template ``t``, offered on ``board``."""

    def __init__(self, t, board=None):
        self.t, self.board = t, board or registry.DEFAULT_BOARD
        self.name = PREFIX + t.name           # never clashes with a starter
        self.title = t.title
        self.help = t.spec.get("help") or ""
        self.fields = tuple(_field(n, d) for n, d in t.params.items()
                            if isinstance(d, dict))

    def all_fields(self):
        own = {f.key for f in self.fields}
        tail = [Field("objective", "Objective", "textarea",
                      help="Empty: the template's prompt, rendered from what you give above. "
                           "You can edit it after Preview.")
                if f.key == "objective" else f for f in TAIL]
        return [f for f in COMMON if f.key not in own] + list(self.fields) + \
            [f for f in tail if f.key not in own]

    def notes(self):
        """What the preview should say that the recipe does not show."""
        out = []
        setup = self.t.spec.get("setup")
        run = setup.get("run") if isinstance(setup, dict) else None
        if run:
            run = "; ".join(str(c) for c in run) if isinstance(run, list) else str(run)
            out.append("template %s has setup commands (%s); wpk does not run them yet "
                       "(docs/prompt-intake.md T5)" % (self.t.name, run))
        return out

    def search(self, key, query, values, h=None):
        from . import get
        d = self.t.params.get(key)
        if not isinstance(d, dict):
            return []
        kind = d.get("kind", "text")
        if kind == "repo":                   # what the clone starter offers
            return get("clone").search("clone", query, dict(values, board=self.board), h)
        if kind == "issue":                  # the issue starter's, in the first repo given
            repo = next((values.get(n) for n, x in self.t.params.items()
                         if isinstance(x, dict) and x.get("kind") == "repo"
                         and values.get(n)), "")
            return get("issue").search("issue", query, {"repo": repo}, h)
        return []

    def recipe(self, values, h=None):
        given = {n: values[n] for n in self.t.params
                 if n in values and values[n] not in ("", None)}
        # Starter fields the page always has: what you typed wins (from_values);
        # ``hold`` is the page's "how to start" choice.
        given.update({k: values[k] for k in templates.OVERRIDES
                      if k not in self.t.params and k != "hold" and values.get(k)})
        given["board"] = self.board
        try:
            return templates.recipe(self.t, given, self.board, h)
        except templates.RenderError as e:
            raise StartError(str(e)) from None


def starter_of(name, board=None, h=None):
    """The starter for ``template:<name>`` on ``board``; StartError if it is not there."""
    n = name[len(PREFIX):] if name.startswith(PREFIX) else name
    t = templates.get(n, board or registry.DEFAULT_BOARD, h)
    if t is None:
        raise StartError("no template %r on board %s" % (n, board or registry.DEFAULT_BOARD))
    return TemplateStarter(t, board)
