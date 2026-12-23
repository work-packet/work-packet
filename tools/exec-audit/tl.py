import json,re,collections,os,glob,datetime as D
T=lambda s:D.datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
def kind(name,inp):
    if name in('Agent','Task'):return 'subagent'
    if name in('AskUserQuestion','ExitPlanMode'):return 'human'
    if name in('Monitor','TaskOutput','BashOutput','ScheduleWakeup'):return 'wait'
    if name!='Bash':return 'other:'+name if name.startswith('mcp') else 'file'
    c=inp.get('command','')
    if re.search(r'\bwpk (job|run)\b',c):return 'wpkjob'
    if re.search(r'\b(sleep \d|tail -f|--pid|\bwait\b|until |inotifywait)',c):return 'wait'
    if re.search(r'\b(pytest|make|ninja|cmake|dfm|verilator|gcc|g\+\+|cargo|npm|npx|tox|ctest|obj_dir|yosys|openroad|sphinx-build|pip|uv|ivpm|python3?|vvp|iverilog|xsim|vsim|bash|sh|\./)',c):return 'run'
    if re.search(r'\b(gh|git (push|fetch|clone|pull))\b',c):return 'net'
    return 'shell'
def load(path):
    ev=[]
    for l in open(path,errors='replace'):
        try:d=json.loads(l)
        except:continue
        if d.get('type') in('user','assistant') and d.get('timestamp') and not d.get('isSidechain'):ev.append(d)
    return ev
def analyse(path):
    ev=load(path)
    if not ev:return None
    r=dict(model=0.,tool=0.,human=0.,after_idle=0.,kinds=collections.Counter(),long=[],prompts=0,turns=0,edits=0,
      usage=collections.Counter(),peak=0,first=None,pre_edit_calls=0,pre_edit_s=0,pre_edit_cw=0,reads=[],calls=0,first_t=T(ev[0]['timestamp']),last_t=T(ev[-1]['timestamp']),modelname=None,ctxsum=0,out=0,edited=0)
    open_={};seen={};prev=None;prev_kind=None;first_edit=None;start=r['first_t']
    for d in ev:
        t=T(d['timestamp']);m=d['message'];c=m.get('content')
        blocks=c if isinstance(c,list) else [{'type':'text','text':c or ''}]
        if d['type']=='assistant':
            u=m.get('usage') or {};mid=m.get('id')
            if m.get('model') and m['model']!='<synthetic>':r['modelname']=m['model']
            if mid not in seen and u:
                ctx=u.get('input_tokens',0)+u.get('cache_read_input_tokens',0)+u.get('cache_creation_input_tokens',0)
                r['calls']+=1;r['ctxsum']+=ctx;r['peak']=max(r['peak'],ctx)
                if r['first'] is None:r['first']=ctx
            if u:seen[mid]=u
            if prev is not None:r['model']+=max(0,t-prev)
            for b in blocks:
                if b.get('type')=='tool_use':
                    k=kind(b['name'],b.get('input') or {});open_[b['id']]=(t,k,b)
                    r['turns']+=1
                    if b['name'] in('Edit','Write','NotebookEdit'):
                        fp=(b['input'] or {}).get('file_path','')
                        if '/.pending/' not in fp and '/state/' not in fp:
                            r['edits']+=1
                            if first_edit is None:first_edit=t;r['pre_edit_calls']=r['calls'];r['pre_edit_s']=t-start
                    if b['name']=='Read':r['reads'].append((b['input'] or {}).get('file_path',''))
            prev=t;prev_kind='a'
        else:
            res=[b for b in blocks if b.get('type')=='tool_result']
            if res:
                for b in res:
                    o=open_.pop(b.get('tool_use_id'),None)
                    if o:
                        dt=max(0,t-(max(prev,o[0]) if prev else o[0]))
                        k=o[1]
                        if k=='human':r['human']+=dt
                        else:
                            r['tool']+=dt;r['kinds'][k]+=dt
                            if dt>120:r['long'].append((dt,k,(o[2]['input'] or {}).get('command') or json.dumps(o[2]['input'])[:200]))
            else:
                if d.get('isMeta'):continue
                txt=' '.join(b.get('text','') for b in blocks if b.get('type')=='text')
                gap=max(0,t-prev) if prev else 0
                if '<task-notification>' in txt or 'wpk:' in txt[:10]:
                    r['tool']+=gap;r['kinds']['bg-wait']+=gap
                    if gap>120:r['long'].append((gap,'bg-wait',txt[:200]))
                else:r['human']+=gap;r['prompts']+=1
            prev=t
    for u in seen.values():
        for k in('input_tokens','cache_read_input_tokens','cache_creation_input_tokens','output_tokens'):r['usage'][k]+=u.get(k) or 0
        r['usage']['cw1h']+=(u.get('cache_creation') or {}).get('ephemeral_1h_input_tokens') or 0
    r['noedit']=first_edit is None
    return r
