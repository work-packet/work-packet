import tl,glob,os,re,json,collections,pickle
P=lambda u:((u.get('input_tokens') or 0)*4+(u.get('output_tokens') or 0)*20+(u.get('cache_read_input_tokens') or 0)*.2+((u.get('cache_creation') or {}).get('ephemeral_1h_input_tokens') or 0)*8+((u.get('cache_creation_input_tokens') or 0)-((u.get('cache_creation') or {}).get('ephemeral_1h_input_tokens') or 0))*5)/1e6
MUT=re.compile(r"write\(|sed -i|cat\s*>|<<.*>\s*\S|tee |git (commit|apply|mv|rm|add)|mkdir|>\s*[\w./$]+\.(py|sv|sh|md|c|h|yaml|toml)")
def is_wrap(b):
    s=json.dumps(b.get('input'));n=b['name']
    if '.pending' not in s:return False
    return n in('Write','Edit') or (n=='Bash' and bool(MUT.search(b['input'].get('command',''))))
def is_mut(b):
    n=b['name']
    return n in('Write','Edit') or (n=='Bash' and bool(MUT.search(b['input'].get('command',''))))
def phases(path):
    """calls: list of dict(t0,t1 model, cost,out, tool secs, muts, wrap)"""
    ev=tl.load(path);calls=[];by={};prev=None;op={}
    for d in ev:
        t=tl.T(d['timestamp']);c=d['message'].get('content');bl=c if isinstance(c,list) else []
        if d['type']=='assistant':
            mid=d['message'].get('id');u=d['message'].get('usage') or {}
            if mid not in by:
                by[mid]=dict(t=t,model=max(0,t-prev) if prev else 0,cost=0,out=0,tool=0,mut=False,wrap=False,long=0,n=0,cw=0,ctx=0,kinds=[]);calls.append(by[mid])
            elif prev: by[mid]['model']+=max(0,t-prev)
            k=by[mid];k['cost']=P(u);k['out']=u.get('output_tokens') or 0;k['cw']=u.get('cache_creation_input_tokens') or 0
            k['ctx']=k['cw']+(u.get('cache_read_input_tokens') or 0)+(u.get('input_tokens') or 0)
            for b in bl:
                if b.get('type')=='tool_use':
                    w=is_wrap(b);k['wrap']|=w;k['mut']|=(not w and is_mut(b));k['n']+=1;op[b['id']]=(mid,t);k['kinds'].append((tl.kind(b['name'],b.get('input') or {}),b))
        else:
            for b in bl:
                if b.get('type')=='tool_result' and b.get('tool_use_id') in op:
                    mid,_=op[b['tool_use_id']];dt=max(0,t-prev) if prev else 0;by[mid]['tool']+=dt;by[mid]['long']=max(by[mid]['long'],dt)
        prev=t
    return calls
def split(calls):
    n=len(calls);i=next((j for j,c in enumerate(calls) if c['mut'] or c['long']>20),n)
    w=n
    # wrap: trailing run starting at first .pending write after which no non-wrap mutation or long run follows
    last=max([j for j,c in enumerate(calls) if c['mut'] or c['long']>20],default=-1)
    w=next((j for j in range(max(last,0),n) if calls[j]['wrap']),n)
    i=min(i,w)
    return calls[:i],calls[i:w],calls[w:]
