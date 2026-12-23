from phases import *;from gaps import *
import statistics as S
I=pickle.load(open('inter.pkl','rb'));R=pickle.load(open('runner.pkl','rb'))
ids={os.path.basename(x)[:-6]:x for x in glob.glob(os.path.expanduser('~/.claude/projects/*/*.jsonl'))}
def agg(paths):
    c=collections.Counter()
    for x in paths:
        cs=phases(x)
        for k in cs:
            for f in('model','cost','out','cw','ctx'):c[f]+=k[f]
            c['calls']+=1
            c['out_cost']+=k['out']*20e-6
    return c
def show(n,c,k):print(n,'n',k,'calls',c['calls'],'cost %.0f'%c['cost'],'$/M out %.1f'%(c['cost']/c['out']*1e6),'avg ctx %dk'%(c['ctx']/c['calls']/1e3),'out/call %d'%(c['out']/c['calls']),'cost/call %.4f'%(c['cost']/c['calls']),'cw tok/out %.2f'%(c['cw']/c['out']),'out tok/s model %.1f'%(c['out']/c['model']))
big=[a for a in I if a['calls']>=20 and a['modelname'] and 'opus-5-' in a['modelname'] and a['client']=='terminal']
print('interactive big',len(big),collections.Counter(a['modelname'] for a in big))
show('inter main',agg(ids[a['sid']] for a in big),len(big))
subs=[y for a in big for y in glob.glob(ids[a['sid']][:-6]+'/subagents/**/*.jsonl',recursive=True)]
def subload(p):
    return p
# subagents are flagged isSidechain; load without the filter
_o=tl.load
def l2(path):
    ev=[]
    for l in open(path,errors='replace'):
        try:d=json.loads(l)
        except:continue
        if d.get('type') in('user','assistant') and d.get('timestamp'):ev.append(d)
    return ev
tl.load=l2;s=agg(subs);show('inter subs',s,len(subs));tl.load=_o
rs=[a for a in R if 'opus' in a['d']['model'] and not a['d']['failed']]
show('runner',agg(ids[a['d']['m']['session_id']] for a in rs),len(rs))
for nm,X in(('inter',big),('runner',rs)):
    m=sum(a['model'] for a in X);t=sum(a['tool'] for a in X);h=sum(a['human'] for a in X)
    print(nm,'model h %.1f tool h %.1f human h %.1f; model share of non-human %.0f%%'%(m/3600,t/3600,h/3600,100*m/(m+t)))
# same packets only
pk={a['pkt'] for a in rs}&{a['pkt'] for a in big}
X=[a for a in big if a['pkt'] in pk];Y=[a for a in rs if a['pkt'] in pk]
print('matched packets',len(pk));show('inter',agg(ids[a['sid']] for a in X),len(X));show('runner',agg(ids[a['d']['m']['session_id']] for a in Y),len(Y))
for nm,Z in(('i',X),('r',Y)):
    m=sum(a['model'] for a in Z);t=sum(a['tool'] for a in Z);print(nm,'model %.1f tool %.1f'%(m/3600,t/3600))
# near-cap commands and polling
near=[];pol=0;polc=0;jobs=0
for a in rs:
    for c in phases(ids[a['d']['m']['session_id']]):
        ks=[k for k,_ in c['kinds']]
        if c['long']>=570:near.append((a['pkt'],a['d']['step'],c['long'],ks))
        if ks and all(k=='wait' for k in ks):pol+=1;polc+=c['cost']
print('calls >=570s',len(near),'in steps',len({n[:2] for n in near}),'hours',sum(n[2] for n in near)/3600)
print('pure wait calls',pol,'cost',polc)
D_=[a['d'] for a in rs]
b=[(0,300),(300,900),(900,1800),(1800,3600),(3600,1e9)]
for lo,hi in b:
    z=[a for a in rs if lo<=(a['d']['duration_s'] or 0)<hi];print('step wall %d-%d min'%(lo/60,min(hi,99999)/60),len(z),'h %.1f'%(sum(a['d']['duration_s'] for a in z)/3600),'tool %.1f'%(sum(a['tool'] for a in z)/3600))
