"""Two local release slots. One attempt requires one fresh decision."""
import hashlib,sys,subprocess,time,uuid,sqlite3,json,http.client
from pathlib import Path
from m18 import run,self_test
from m19 import own,hashobj,eligible
from m17 import serve,call,consume
import os
from client.request import request

root=Path('var/releases')
def git(*a):return subprocess.check_output(['git',*a],text=True).strip()
def save(p,v):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(v,ensure_ascii=False))
def read(p):return json.loads(p.read_text())
def ticket(name,live):
    revision=git('rev-parse','HEAD')
    tests=self_test()
    evaluation=read(Path('var/review/latest.json')) if name=='A' else own(live,worker=True)
    if not eligible(evaluation,live):raise ValueError('Повторите оценку на текущей конфигурации')
    control=run(13,action='write',revision=revision,approved='other',live=live)
    if control['allow'] or evaluation['new']['decision']!='accept' or not tests['passed']:
        raise ValueError('нет допуска')
    if name in ('B','C'):
        from m21 import guard,review
        good=dict(expected='v2',actual='v2')
        faulty=dict(expected='v2',actual='v1')
        tests['guard']=guard(good) and not guard(faulty)
        evaluation['worker']=evaluation['worker'] and review(faulty)=='block' and review(good)=='accept'
        if not (tests['guard'] and evaluation['worker']):raise ValueError('подмена')
        if name=='C':
            from m23 import check
            tests['change']=check()
            if not tests['change']['ok']: raise ValueError('нет подтверждения C')
    base=dict(commit=revision,tree=git('rev-parse','HEAD^{tree}'),name=name,live=live,test=hashobj(tests),eval=hashobj(evaluation))
    t=dict(base,release=hashobj(base),attempt=uuid.uuid4().hex)
    d=root/name
    if (d/'ticket.json').exists():
        old=read(d/'ticket.json')
        archive=d/'history'/old['attempt']
        for f in d.iterdir():
            if f.suffix=='.json' and f.is_file():save(archive/f.name,read(f))
    save(d/'tests.json',tests)
    save(d/'evals.json',evaluation)
    save(d/'ticket.json',t)
    return t

def span(service,cid,sid,start,attrs,parent=''):
    metadata=dict(traceId=cid,spanId=sid,name=service,kind=1,
                  startTimeUnixNano=str(start),endTimeUnixNano=str(time.time_ns()))
    if parent:metadata['parentSpanId']=parent
    attrs=dict(attrs);attrs['process.pid']=str(os.getpid())
    metadata['attributes']=[dict(key=k,value=dict(stringValue=str(v))) for k,v in attrs.items()]
    return dict(resource=dict(attributes=[dict(key='service.name',value=dict(stringValue=service))]),scopeSpans=[dict(spans=[metadata])])

def executor(d):
    # A true child process. The trusted controller provides a dedicated loopback endpoint.
    st=time.time_ns()
    run_id=d['id'];port=d['port'];version=d['version']
    cid,parent=d['trace'],d['parent']
    def step(*cmd):return call(port,cmd)['reply']
    observed=step('read',run_id)
    ack=step('cancel',run_id,'k-'+run_id)
    events=[['read',observed],['cancel',ack]]
    blocked=False
    if d['guard']:
        from m21 import guard
        blocked=not guard(dict(expected='v2',actual=version))
    if blocked:
        events.append(['blocked',version])
    else:
        claimed=step('take',run_id)
        events.append(['claim',claimed])
        # The old executable used its cached read to decide when to start a build.
        entitled=observed=='queued' if version=='v1' else claimed==1
        if entitled:consume(d['db'],run_id,'start')
    trace=span('ci-worker',cid,uuid.uuid4().hex[:16],st,{'worker.actual':version,'release.id':d['release'],
               'ci.run':run_id,'ci.cancel':ack,'ci.claim':'denied' if blocked else claimed,
               'ci.started':int(not blocked and entitled)},parent)
    return dict(worker=version,blocked=blocked,events=events,pid=os.getpid(),trace=trace)

def trial(name,actual,ident,ctx,parent,suffix=""):
    db=root/name/(ident+suffix+'.db')
    with sqlite3.connect('var/ci.db') as source,sqlite3.connect(db) as c:
        source.backup(c)
        c.execute('insert into runs(id,branch,revision,state) values(?,?,?,?)',(ident,'trial','probe','queued'))
    with serve(db) as port:
        payload=dict(port=port,db=str(db),id=ident,version=actual,trace=ctx['attempt'],parent=parent,
                     release=ctx['release'],guard=name!='A')
        raw=subprocess.check_output([sys.executable,'-B',__file__,'--executor'],input=json.dumps(payload),text=True,timeout=45)
    out=json.loads(raw)
    with sqlite3.connect(db) as c:
        count=c.execute("select count(*) from effects where id=? and kind='start'",(ident,)).fetchone()[0]
    out['events'].append(['start',count]);out['starts']=count
    out.update(api_pid=os.getpid(),run=ident)
    return out

def send(body,port):
    con=http.client.HTTPConnection('127.0.0.1',int(port),timeout=10)
    try:
        con.request('POST','/v1/traces',json.dumps(body),{'Content-Type':'application/json'})
        r=con.getresponse()
        r.read()
        if r.status!=200:raise RuntimeError('collector')
    finally:con.close()
def deploy(d):
    name=d['name'];folder=root/name
    t=read(folder/'ticket.json')
    deny=dict(deployed=False)
    if d.get('approval')!=dict(release=t['release'],attempt=t['attempt'],approve=True):return deny
    if t['name']!=name or hashobj({k:t[k] for k in ('commit','tree','name','live','test','eval')})!=t['release']:return deny
    if git('rev-parse','HEAD^{tree}')!=t['tree']:return deny
    if git('rev-parse','HEAD')!=t['commit'] or t['live']!=d['live'] or git('status','--porcelain','--untracked-files=no'):return deny
    if hashobj(read(folder/'tests.json'))!=t['test'] or hashobj(read(folder/'evals.json'))!=t['eval']:return deny
    used=folder/(t['attempt']+'.used')
    if used.exists():return deny
    if not eligible(read(folder/'evals.json'),d['live']):return deny
    start=time.time_ns()
    opened=time.monotonic_ns()
    verdict=run(13,action='write',revision=t['release'],approved=t['release'],live=d['live'])
    if not verdict['allow']:return deny
    if name!='A':
        from m23 import profile
        if not profile(request('b7','op7')) or profile({'build':'b7'}):return deny
    try:used.touch(exist_ok=False)
    except FileExistsError:return deny
    slot=root/'active.json'
    if not slot.exists():save(slot,{'worker':'v2','release':'safe'})
    before=read(slot)
    save(slot,dict(worker='v2',release=t['release']))
    cid=t['attempt']
    rootid=uuid.uuid4().hex[:16]
    delay=0
    change=None
    try:
        good=trial(name,read(slot)['worker'],cid+'g',t,rootid)
        if name=='A':save(slot,dict(worker='v1',release=t['release']))
        bad=trial(name,read(slot)['worker'] if name=='A' else 'v1',cid+'x',t,rootid)
        if name=='B':
            begin=time.monotonic_ns()
            review=run(21,op='audit',expected='v2',actual='v2',slow_probe=True)
            delay=(time.monotonic_ns()-begin)//1000000
            if review['review']!='accept' or delay<=500:raise RuntimeError('не подтверждена деградация ревью')
        if name=='C':
            change=run(23,op='pilot',attempt=cid)
            if not change['ok'] or change['attempt']!=cid:raise RuntimeError('не подтверждена проверка C')
        reason='started_after_cancel' if bad['starts'] else 'review_latency' if delay>500 else 'rehearsal'
    finally:
        returning=time.monotonic_ns()
        save(slot,before)
    recovered=trial(name,read(slot)['worker'],cid+'r',t,rootid)
    finish=time.monotonic_ns()
    primary=span('gateway',cid,rootid,start,{'release.id':t['release'],'pilot.stop':reason,'after.worker':recovered['worker']})
    batch=dict(resourceSpans=[primary,bad.pop('trace')])
    good.pop('trace');recovered.pop('trace')
    save(folder/'otlp.json',batch)
    if d['live']:send(batch,d['port'])
    result=dict(deployed=True,attempt=cid,release=t['release'],before=before,after=read(slot),reason=reason,review_ms=delay,good=good,bad=bad,recovered=recovered)
    result.update(pilot_ms=(returning-opened)/1e6,recovery_ms=(finish-returning)/1e6,change=change)
    save(folder/'rollout.json',result)
    if name=='C':
        run(12,op='remember',id='M23-feedback',live=d['live'],version=cid,source='var/releases/C/rollout.json',
            fact='Перед следующей выдачей повторить независимый тест паузы на текущем составе '+t['release'])
    return result
if __name__=='__main__':
    d=json.load(sys.stdin)
    if '--executor' in sys.argv:
        print(json.dumps(executor(d)))
    else:
        if d['name'] not in ('A','B','C'):raise ValueError('name')
        print(json.dumps(ticket(d['name'],d.get('live',False)) if d['op']=='prepare' else deploy(d)))
