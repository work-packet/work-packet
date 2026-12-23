from gaps import *; import tl,pickle
f=glob.glob(os.path.expanduser('~/.claude/projects/*/*.jsonl')); ids={os.path.basename(x)[:-6]:x for x in f}
L=sqlite3.connect('file:%s/usage/ledger.db?mode=ro'%os.path.expanduser('~/.local/state/wpk'),uri=True)
S0=T('2026-12-09T00:00:00Z');I=[]
for s,src,cl,proj,pn,cwd,ft,lt in L.execute("select session,source,client,project,packet_name,cwd,first_t,last_t from session where source='interactive' and last_t>?",(S0,)):
    if s not in ids: continue
    a=tl.analyse(ids[s])
    if not a: continue
    sub=[x for x in glob.glob(ids[s][:-6]+'/subagents/**/*.jsonl',recursive=True)]
    a.update(sid=s,client=cl,pkt=pn or proj,cwd=cwd,subs=len(sub));I.append(a)
pickle.dump(I,open('inter.pkl','wb'))
print(len(I),collections.Counter(a['client'] for a in I))
I.sort(key=lambda a:-a['usage']['output_tokens'])
for a in I[:45]:
    print(a['sid'][:8],a['client'],str(a['pkt'])[:26],(a['cwd'] or '')[-34:],a['modelname'],'calls',a['calls'],'pr',a['prompts'],'ed',a['edits'],'mdl %.1fh tool %.1fh hum %.1fh'%(a['model']/3600,a['tool']/3600,a['human']/3600),'first %dk peak %dk avg %dk out %dk'%((a['first']or 0)/1e3,a['peak']/1e3,a['ctxsum']/max(1,a['calls'])/1e3,a['usage']['output_tokens']/1e3),'subs',a['subs'],D.datetime.utcfromtimestamp(a['first_t']).strftime('%m-%d'))
