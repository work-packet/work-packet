"""The console agent's replies as Markdown (docs/console.md).

A reply is rendered on the server, with markdown-it and raw HTML escaped, the
way the packet page renders reports (``data.md``). The drawer and the
conversation page put the HTML in as it comes. On top of Markdown:

- a bare ``http(s)://`` URL in the text becomes a link;
- a file path the agent names (in text, in a code span, or as a link target)
  becomes a link to ``/console/c/<id>/file`` when the file is there and inside
  the conversation's folders (its ``cwd``, or its project's). That page shows
  it read-only (``resolve``), so the link gives no more than the agent has.

Every link opens in a new tab, so the conversation stays where it is.
"""

import os
import re
import urllib.parse

_URL = re.compile(r"https?://[^\s<>\"'`]+")
# A path-like word: an absolute, ~ or ./ path, or a relative one with a folder
# part or an extension. Then an optional :line[:col] that the link drops.
_PATH = re.compile(r"(?<![\w/.~:@-])((?:~|\.{1,2})?/?[\w.+-]+(?:/[\w.+-]+)*/?)(:\d+(?::\d+)?)?")
_TRAIL = ".,;:!?"


def roots(meta):
    """The real folders a conversation's file links may point into."""
    out = []
    for d in (meta.get("cwd"), meta.get("project_dir")):
        if d and os.path.isdir(d):
            r = os.path.realpath(d)
            if r not in out:
                out.append(r)
    return out


def resolve(meta, path):
    """The real path of ``path`` (absolute, ``~``, or relative to the
    conversation's ``cwd``) if it exists inside ``roots(meta)``; else None."""
    if not isinstance(path, str) or not path or "\0" in path:
        return None
    p = os.path.expanduser(path)
    if not os.path.isabs(p):
        if not meta.get("cwd"):
            return None
        p = os.path.join(meta["cwd"], p)
    p = os.path.realpath(p)
    for r in roots(meta):
        if (p == r or p.startswith(r + os.sep)) and os.path.exists(p):
            return p
    return None


def file_href(meta, real):
    return "/console/c/%s/file?path=%s" % (urllib.parse.quote(meta["id"]),
                                           urllib.parse.quote(real))


def _pathish(s):
    return "/" in s.rstrip("/") or s.startswith("~") or re.search(r"\w\.[A-Za-z]\w{0,7}$", s)


def render(text, meta):
    """``text`` (Markdown) as HTML, with links as the module says; None
    without markdown-it-py (the drawer then shows the text as it is)."""
    try:
        from markdown_it import MarkdownIt
        from markdown_it.token import Token
    except ImportError:
        return None
    from .data import _md
    m = _md(MarkdownIt)
    cache = {}

    def real(path):
        if path not in cache:
            cache[path] = resolve(meta, path) if meta.get("id") else None
        return cache[path]

    def tok(type_, tag, nesting, content=None, attrs=None):
        t = Token(type_, tag, nesting)
        if content is not None:
            t.content = content
        for k, v in (attrs or {}).items():
            t.attrSet(k, v)
        return t

    def a(href, inner):
        return [tok("link_open", "a", 1, attrs={"href": href})] + inner + \
               [tok("link_close", "a", -1)]

    def split_text(s):
        """[(start, end, href)] for the URLs and existing paths in ``s``."""
        hits = []
        for mt in _URL.finditer(s):
            e = mt.end()
            while e > mt.start() and s[e - 1] in _TRAIL + ")]":
                e -= 1
            hits.append((mt.start(), e, s[mt.start():e]))
        taken = [(h[0], h[1]) for h in hits]
        for mt in _PATH.finditer(s):
            st, e = mt.span(1)
            if any(st < b and e > x for x, b in taken):
                continue
            while e > st and s[e - 1] in _TRAIL:
                e -= 1
            cand = s[st:e]
            if not cand or not _pathish(cand):
                continue
            r = real(cand)
            if r is None:
                continue
            end = mt.end(2) if mt.group(2) and e == mt.end(1) else e
            hits.append((st, end, file_href(meta, r)))
        return sorted(hits)

    def rule(state):
        for blk in state.tokens:
            if not blk.children:
                continue
            out, depth = [], 0
            for t in blk.children:
                if t.type == "link_open":
                    depth += 1
                    href = t.attrGet("href") or ""
                    if href and not re.match(r"[a-zA-Z][\w+.-]*:", href) and not href.startswith("#"):
                        r = real(urllib.parse.unquote(href.split("#")[0]))
                        if r is not None:
                            t.attrSet("href", file_href(meta, r))
                elif t.type == "link_close":
                    depth -= 1
                if depth or t.type not in ("text", "code_inline"):
                    out.append(t)
                    continue
                if t.type == "code_inline":
                    c = t.content.strip()
                    whole = _URL.fullmatch(c)
                    if whole:
                        out += a(c, [t])
                        continue
                    mt = _PATH.fullmatch(c)
                    r = real(mt.group(1)) if mt and _pathish(mt.group(1)) else None
                    out += a(file_href(meta, r), [t]) if r else [t]
                    continue
                at = 0
                for st, e, href in split_text(t.content):
                    if st > at:
                        out.append(tok("text", "", 0, t.content[at:st]))
                    out += a(href, [tok("text", "", 0, t.content[st:e])])
                    at = e
                out.append(t if at == 0 else tok("text", "", 0, t.content[at:]))
            blk.children = [x for x in out if x.type != "text" or x.content]
        # every link, the agent's own included, opens a new tab
        for blk in state.tokens:
            for t in blk.children or ():
                if t.type == "link_open":
                    t.attrSet("target", "_blank")
                    t.attrSet("rel", "noopener")

    m.core.ruler.push("console_links", rule)
    return m.render(text or "")


def parts(ev, meta):
    """A ``say`` event's text as ``[{"html"} | {"text"} | {"prop": i}]``: its
    Markdown between the proposals (slash commands on lines of their own, which
    the drawer shows with Run and Dismiss), ``prop`` indexing ``ev["props"]``."""
    at = {p["at"]: n for n, p in enumerate(ev.get("props") or [])}
    out, chunk = [], []

    def flush():
        if chunk:
            src = "\n".join(chunk)
            if src.strip():
                h = render(src, meta)
                out.append({"html": h} if h is not None else {"text": src})
            del chunk[:]

    for i, ln in enumerate((ev.get("text") or "").split("\n")):
        if i in at:
            flush()
            out.append({"prop": at[i]})
        else:
            chunk.append(ln)
    flush()
    return out


def wire(ev, meta):
    """``ev`` as the browser gets it: a ``say`` with its ``parts``."""
    if ev.get("k") != "say" or meta is None:
        return ev
    return dict(ev, parts=parts(ev, meta))
