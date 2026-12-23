from gaps import *; import tl,pickle
f=glob.glob(os.path.expanduser('~/.claude/projects/*/*.jsonl')); ids={os.path.basename(x)[:-6]:x for x in f}
R=[]
for p,l in steps.items():
    for d in l:
        x=ids.get(d['m'].get('session_id'))
        if x:
            a=tl.analyse(x)
            if a:a['pkt']=names.get(p);a['d']=d;R.append(a)
pickle.dump(R,open('runner.pkl','wb'))
print(len(R))
tot=lambda k:sum(a[k] for a in R)/3600
print('dur',sum((a['d']['duration_s'] or 0) for a in R)/3600,'api',sum((a['d']['api_s'] or 0) for a in R)/3600,'model',tot('model'),'tool',tot('tool'),'human',tot('human'))
K=collections.Counter()
for a in R:K.update(a['kinds'])
print({k:round(v/3600,2) for k,v in K.most_common()})
L=sorted([(x[0],x[1],a['pkt'],a['d']['step'],x[2][:170]) for a in R for x in a['long']],reverse=True)
print('calls>120s',len(L),'h',sum(x[0] for x in L)/3600,'>600s',sum(x[0]>600 for x in L),sum(x[0] for x in L if x[0]>600)/3600)
for x in L[:45]:print(round(x[0]),*x[1:4],repr(x[4]))
