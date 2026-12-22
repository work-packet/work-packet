import os, collections
from work_packet import registry, layout, frontmatter
h = registry.home()
es = registry.entries(h)
tot = collections.Counter(); life = collections.Counter(); fs = collections.Counter()
for e in es:
    p = e["path"]; rd = layout.runs_dir(p)
    fs[os.path.realpath(p).split("/")[1]] += 1
    if not os.path.isdir(rd):
        tot["no_runs_dir"] += 1; continue
    tot["projects_with_runs"] += 1
    for w in os.listdir(rd):
        pd = os.path.join(rd, w)
        if not os.path.isdir(pd): continue
        tot["packets"] += 1
        try:
            m, _ = frontmatter.load(os.path.join(pd, "status.md"))
            if pd.endswith(e["root"]): life[(m.get("lifecycle") or "open", m.get("state"))] += 1
        except Exception: tot["badstatus"] += 1
        sd = os.path.join(pd, "steps")
        if os.path.isdir(sd):
            for s in os.listdir(sd):
                tot["steps"] += 1
                for dp, dn, fn in os.walk(os.path.join(sd, s)):
                    tot["step_files"] += len(fn)
                    for f in fn:
                        if f == "transcript.jsonl": tot["transcript_bytes"] += os.path.getsize(os.path.join(dp, f))
        j = os.path.join(pd, "journal.jsonl")
        if os.path.exists(j): tot["journal_bytes"] += os.path.getsize(j)
        for dp, dn, fn in os.walk(pd): tot["all_files"] += len(fn)
print("entries", len(es), dict(tot)); print("root lifecycle/state", dict(life)); print("fs", dict(fs))
