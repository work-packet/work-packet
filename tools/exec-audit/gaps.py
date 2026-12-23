import sqlite3,json,collections,glob,os,datetime as D,statistics as S,sys
SINCE=sys.argv[1] if len(sys.argv)>1 else '2026-12-09'
T=lambda s:D.datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
c=sqlite3.connect('file:%s/history/history.db?mode=ro'%os.path.expanduser('~/.local/state/wpk'),uri=True)
names=dict(c.execute("select id,name from packet"))
steps=collections.defaultdict(list)
for p,f,st,en,s,m in c.execute('select packet,folder,start,"end",stats,meta from step where start>? order by start',(SINCE,)):
    d=json.loads(s); d['folder']=f; d['s']=T(st); d['e']=T(en) if en else None; d['m']=json.loads(m) if m else {}
    steps[p].append(d)
jr={}
for root in ['/packets']:
    for dp,dn,fn in os.walk(root):
        dn[:]=[x for x in dn if x not in('node_modules','.git','work','packages','steps','build','state','.pending')]
        if 'journal.jsonl' in fn:
            w=os.path.basename(dp); jr.setdefault(w,os.path.join(dp,'journal.jsonl'))
def journal(p):
    f=jr.get(p)
    if not f: return None
    o=[]
    for l in open(f):
        try:o.append(json.loads(l))
        except:pass
    return o
if __name__=='__main__':
    q=lambda x,p:sorted(x)[min(len(x)-1,int(len(x)*p))] if x else 0
    now=[];other=collections.Counter();between=collections.Counter();tot=0;nj=0
    for p,l in steps.items():
        j=journal(p)
        if j is None:nj+=1
        for a,b in zip(l,l[1:]):
            g=b['s']-a['e']
            if a['resume']=='now' and not a['failed']:
                inter=[] if j is None else [r['type'] for r in j if r.get('t') and a['e']+0<=T(r['t'])<=b['s'] and r['type'] not in('step-start','step-end')]
                now.append((g,names.get(p),a['step'],b['step'],a['e'],tuple(inter)))
                if g>60: between[tuple(sorted(set(inter)))]+=1
            else: other[str(a['resume'])[:14]]+=g/3600
    print('packets',len(steps),'nojournal',nj)
    gs=[x[0] for x in now]
    print('now gaps n',len(gs),'sum h',sum(gs)/3600,'median',S.median(gs),'p75',q(gs,.75),'p90',q(gs,.9),'p99',q(gs,.99))
    for lo,hi in((-999,10),(10,20),(20,30),(30,60),(60,300),(300,1800),(1800,1e9)):
        k=[g for g in gs if lo<=g<hi];print(lo,hi,len(k),round(sum(k)/3600,2))
    print(between.most_common(20)); print({k:round(v,1) for k,v in other.items()})
    for x in sorted(now,reverse=True)[:40]:print(round(x[0]),x[1],x[2],x[3],D.datetime.utcfromtimestamp(x[4]),x[5][:8])
