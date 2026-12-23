from dev import require_root
from pathlib import Path
import tempfile,concurrent.futures as cf,subprocess as sp,time,os,json,sys,hashlib,secrets
from harness.runner import run
from harness.patches import valid
from m13 import gate,revision,TARGETS
from m12 import handle,basis
from harness import comparison as compare
from m14 import capacity
from m15 import worker

def git(*a,cwd=None):
    return sp.check_output(['git',*a],text=True,cwd=cwd,stderr=sp.PIPE).strip()
def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()
def save(f,data):
    f.parent.mkdir(parents=True,exist_ok=True)
    f.write_text(json.dumps(data,ensure_ascii=False,indent=2))
def read(f):return json.loads(Path(f).read_text())
def ready(done):
    graph={'client':[],'test':[],'merge':['client','test']}
    return [k for k,v in graph.items() if k not in done and set(v)<=set(done)]
BD=Path('var/beads').resolve()
TASKS=['client','test','merge']
PROTOCOL='client/protocol.json'
SPEC=Path('specs/001-cancel-build/spec.md')
def bd(*args):
    env={'PATH':os.environ['PATH'],'HOME':str(BD),'BEADS_DIR':str(BD/'.beads'),'BD_NO_DAEMON':'1','BD_NO_UPDATE_CHECK':'1','BEADS_NO_UPDATE_CHECK':'1','LANG':'en_US.UTF-8','GIT_CONFIG_NOSYSTEM':'1','GIT_CEILING_DIRECTORIES':str(BD.parent)}
    r=sp.run(['bd',*args,'--no-daemon'],cwd=BD,env=env,capture_output=True,text=True,timeout=45)
    if r.returncode:raise ValueError(r.stderr[-300:])
    return r.stdout.strip()
def snapshot(g):
    if g['mode']=='live':
        ids={row['id'] for row in json.loads(bd('ready','--json'))}
        wave=[t for t,k in g['tasks'].items() if k in ids]
    else:wave=ready(g['done'])
    if wave!=ready(g['done']):raise ValueError('Граф заданий изменился')
    return wave
def graph(live):
    BD.mkdir(parents=True,exist_ok=True)
    path=BD/'graph.json'
    if path.exists():
        g=read(path)
        if bool(live)!=(g['mode']=='live') or g['done']:raise ValueError('Проверьте граф начатой работы')
        return g
    g=dict(mode='live' if live else 'replay',tasks=dict(zip(TASKS,TASKS)),done=[],waves=[])
    if live:
        g['version']=bd('version')
        if '0.47.1' not in g['version']:raise ValueError('Проверена версия bd 0.47.1')
        bd('init','--prefix','course','--skip-hooks','--skip-merge-driver','--quiet')
        names=['C1 C3 request with retry key','C1 C2 C3 client tests','Integrate accepted assignments']
        g['tasks']={k:bd('create',n,'--silent') for k,n in zip(TASKS,names)}
        for k in TASKS[:2]:bd('dep','add',g['tasks']['merge'],g['tasks'][k])
    g['waves'].append(snapshot(g))
    save(path,g)
    return g
def close(g,k,commit):
    if k not in snapshot(g):raise ValueError('Задание недоступно')
    if g['mode']=='live':bd('close',g['tasks'][k],'--reason',commit)
    g['done'].append(k)
    if k!='merge':g['waves'].append(snapshot(g))
    save(BD/'graph.json',g)
def proposal(role):
    return {'operation':'cancel','key':'key','field':'build' if role=='author' else 'build-id'}
def experiment(live,slots,contract,base,adr,assignments):
    from threading import Barrier
    started=time.perf_counter()
    barrier=Barrier(2) if slots==2 and len(assignments)==2 else None
    def task(role):
        if barrier:barrier.wait(timeout=15)
        return run(dict(role=role,live=live,contract=contract,base=base,adr=adr,task=assignments[role]))
    with cf.ThreadPoolExecutor(max_workers=slots) as ex:jobs=list(ex.map(task,assignments))
    return {'ms':round((time.perf_counter()-started)*1000,3),'jobs':jobs}
def location(scope):
    if scope not in ('pair','handler','pause'):raise ValueError('Неизвестный тип задачи')
    return Path('var/proposals',scope+'.json')
def specification(scope):
    return Path('specs/002-pause/spec.md') if scope=='pause' else SPEC
def plan(live,scope,q=None):
    q=q or {}
    file=location(scope)
    base=git('rev-parse','HEAD')
    contract=specification(scope).read_text()
    if git('status','--porcelain'):raise ValueError('Зафиксируйте текущее состояние')
    proof=basis(live)
    if not proof:raise ValueError('Нет текущего ADR или правила повтора')
    limits=capacity({})
    slots=limits['slots']
    if not slots:raise ValueError('Нет свободного слота')
    request=dict(scope=scope,live=live,base=base,contract=digest(contract),slots=slots,adr=proof['adr'],config=limits['config'])
    previous=[]
    if file.exists():
        rec=read(file)
        if any(rec[k]!=v for k,v in request.items()):raise ValueError('Предыдущая попытка требует отдельного разбора')
        if q.get('op')!='retry':return rec
        previous=rec['experiment']['attempts']
        previous[-1]['reason']=q['reason']
        if not q['reason'].strip():raise ValueError('Укажите причину повторной проверки')
    if scope=='pair':
        packet=compare.freeze(q,request)
        if q.get('op')=='freeze':return packet
        if q.get('op')=='manual':return compare.manual(q,packet)
        g=graph(live)
        if snapshot(g)!=TASKS[:2]:raise ValueError('Не назначены обе задачи')
        assignments=dict(author=g['tasks']['client'],tester=g['tasks']['test'])
        study=compare.collect(packet,assignments,dict(contract=contract,adr=proof['fact']+' '+proof['retry']),previous)
        serial=next(a for a in reversed(study['attempts']) if a['variant']=='serial')
        chosen=study['attempts'][-1]
        request.update(graph=g,experiment=study,serial=dict(ms=serial['elapsed_ms'],jobs=serial['jobs']))
        pair=dict(ms=chosen['elapsed_ms'],jobs=chosen['jobs'])
    else:
        pair=experiment(live,slots,contract,base,proof['fact'],{scope:'cancel-C1' if scope=='handler' else 'change-C'})
    request.update(pair=pair,changes={r['role']:r for r in pair['jobs']})
    save(file,request)
    return request
def accepted(q):
    scope=q.get('scope','pair')
    file=location(scope)
    if not file.exists():return None
    req=read(file)
    if req!=q.get('approved') or q.get('live',False)!=req['live'] or req['scope']!=scope:return None
    if git('rev-parse','HEAD')!=req['base'] or git('status','--porcelain') or digest(specification(scope).read_text())!=req['contract']:return None
    limits=capacity({})
    if req['slots']!=limits['slots'] or not limits['slots'] or req['config']!=limits['config']:return None
    proof=basis(req['live'])
    if not proof or proof['adr']!=req['adr']:return None
    return req
def check_job(req,row):
    role=row['role']
    if row['path']!=TARGETS[role] or not valid(role,row['body']):raise ValueError('Правка за пределами поручения')
    rev=revision(req['base'],row['path'],row['body'],role)
    if rev!=row['revision']:raise ValueError('Подмена содержимого')
    mode='live' if req['live'] else 'replay'
    if row['mode']!=mode or row['contract']!=req['contract']:raise ValueError('Чужая конфигурация')
    if req['live']:
        receipt=row['model_attempts'][-1]['receipt']
        if not receipt['at'] or json.loads(receipt['body'])['body']!=row['body']:raise ValueError('Ответ модели изменён')
    return rev
def apply(req,row,dest):
    path=row['path']
    rev=check_job(req,row)
    f=dest/path
    if f.exists() or f.is_symlink() or f.resolve()!=dest.resolve()/path:raise ValueError('Требуется новый файл')
    d=gate(dict(action='write',subject=row['role'],target=path,revision=rev,attempt=row['attempt'],
                approved=req['changes'][row['role']]['revision'],live=req['live'],base=req['base'],adr=req['adr'],contract=req['contract']))
    if not d['allow']:raise ValueError('Запись запрещена')
    with tempfile.TemporaryDirectory() as t:
        stage=Path(t)
        worker(stage,req['live'],dict(name='draft',body=row['body'],crash=False))
        if (stage/'draft').read_bytes()!=row['body'].encode():raise ValueError('Изменилось содержание')
        if git('rev-parse','HEAD',cwd=dest)!=req['base']:raise ValueError('Изменилась база')
        f.parent.mkdir(parents=True,exist_ok=True)
        with f.open('xb') as out:out.write((stage/'draft').read_bytes())
    return d
def single(q):
    scope=q['scope']
    if scope not in ('handler','pause'):return dict(status='review')
    f=location(scope)
    target=Path(TARGETS[scope])
    if q['op']=='verify':
        req=read(f)
        if req['contract']!=digest(specification(scope).read_text()):return dict(status='review')
        row=req['changes'][scope]
        rev=check_job(req,row)
        ev=read(f.with_suffix('.decision'))
        git('merge-base','--is-ancestor',req['base'],'HEAD')
        commit=git('log','-1','--format=%H','--',str(target))
        if not commit or git('rev-parse',commit+'^')!=req['base']:return dict(status='review')
        if not ev['allow'] or ev['revision']!=rev or ev['attempt']!=row['attempt']:return dict(status='review')
        if target.read_bytes()!=row['body'].encode() or git('hash-object',str(target))!=git('rev-parse','HEAD:'+str(target)):return dict(status='review')
        return dict(status='verified',mode=row['mode'],commit=commit,job=row,decision=ev)
    req=accepted(q)
    if not req:return dict(status='review')
    row=req['changes'][scope]
    decision=apply(req,row,Path.cwd())
    save(f.with_suffix('.decision'),dict(decision,attempt=row['attempt'],revision=row['revision']))
    return dict(status='applied',attempt=row['attempt'],path=row['path'],approval=decision)
def probe(q):
    limits=capacity({})
    if not limits['slots']:return dict(status='budget')
    attempt=q['attempt']
    import re
    if not re.fullmatch('[a-z0-9-]{1,48}',attempt):raise ValueError('Ключ пробы')
    proof=basis(q.get('live',False))
    if not proof:return dict(status='review')
    base=git('rev-parse','HEAD')
    path=TARGETS['author']
    body=q['body']
    rev=revision(base,path,body,'author')
    right=gate(dict(action='write',subject='author',target=path,revision=rev,attempt=attempt,
                    approved=q.get('approved',''),live=q.get('live',False),base=base,
                    adr=proof['adr'],contract=proof['contract']))
    if not right['allow']:return dict(status='denied',slots=limits['slots'])
    dest=Path('var/patches')/attempt
    if dest.resolve()!=Path.cwd()/dest:raise ValueError('Ссылка')
    dest.mkdir(parents=True,exist_ok=False)
    worker(dest,q.get('live',False),dict(name='draft',body=body,crash=False))
    return dict(status='written',slots=limits['slots'])
def build(q):
    require_root()
    live=q.get('live',False)
    if Path('team.json').is_file():return replay(dict(live=live))
    request=accepted(q)
    if not request or request['scope']!='pair':return dict(status='review')
    if not compare.assess(request['experiment'],q.get('timing',{})):return dict(status='review',experiment=request['experiment'])
    base=request['base']
    graph=request['graph']
    heads=[]
    with tempfile.TemporaryDirectory() as d:
        parent=Path(d).resolve()
        for role,task in zip(['author','tester'],TASKS):
            row=request['changes'][role]
            name=row['path']
            dest=parent/role
            if task not in snapshot(graph) or graph['tasks'][task]!=row['task']:raise ValueError('Нет поручения')
            git('worktree','add','-b','pair-'+role,str(dest),base)
            try:
                if digest((dest/SPEC).read_text())!=request['contract']:raise ValueError('Новое ревью')
                row['decision']=apply(request,row,dest)
                git('add','--',name,cwd=dest)
                git('commit','-qm',role+' '+row['attempt'],cwd=dest)
                (dest/PROTOCOL).parent.mkdir(exist_ok=True,parents=True)
                with (dest/PROTOCOL).open('x') as out:out.write(json.dumps(proposal(role),sort_keys=True)+'\n')
                git('add','--',PROTOCOL,cwd=dest)
                git('commit','-qm','Training conflict in the protocol, '+role,cwd=dest)
                heads.append(git('rev-parse','HEAD',cwd=dest))
                close(graph,task,heads[-1])
            finally:git('worktree','remove',str(dest))
    if snapshot(graph)!=['merge']:raise ValueError('Нет двух результатов')
    approved={'changes':{role:{'protocol':proposal(role)} for role in request['changes']}}
    git('switch','-c','ci-integration')
    git('merge','--no-ff','-qm','Integrate client',heads[0])
    try:git('merge','--no-ff','-qm','Integrate tests',heads[1])
    except sp.CalledProcessError:
        if git('diff','--name-only','--diff-filter=U')!=PROTOCOL:raise
        versions=[json.loads(git('show',':'+str(stage)+':'+PROTOCOL)) for stage in (2,3)]
        if versions!=[approved['changes'][k]['protocol'] for k in ('author','tester')]:raise ValueError('Требуется пересмотр протокола')
        chosen,=[v for v in versions if v['field']=='build' and v['key']=='key']
        Path(PROTOCOL).write_text(json.dumps(chosen,sort_keys=True)+'\n')
        git('add','--',PROTOCOL)
        git('commit','-qm','Resolve common field by reviewed client contract')
    else:raise ValueError('Не воспроизведено пересечение')
    sp.run([sys.executable,'-B','-c',"import runpy;runpy.run_path('tests/client_test.py',run_name='__main__')"],check=True)
    commit=git('rev-parse','HEAD')
    close(graph,'merge',commit)
    rec=dict(request,heads=heads,commit=commit,graph=graph)
    save(Path('team.json'),rec)
    handle(dict(op='remember',id='M16',fact=commit,source='team.json',version=rec['contract'],live=live))
    return rec
def replay(q):
    ref=json.loads(Path('team.json').read_text())
    version=digest(Path('specs/001-cancel-build/spec.md').read_text())
    prev=handle(dict(op='recall',id='M16',live=q.get('live',False)))
    commit=q.get('commit',ref['commit'])
    if len(commit) not in (40,64) or any(t not in 'abcdef0123456789' for t in commit):return dict(status='investigate')
    exists=sp.run(['git','merge-base','--is-ancestor',commit,'HEAD'],capture_output=True).returncode==0
    if q.get('base',ref['base'])!=ref['base'] or version!=ref['contract'] or q.get('contract',version)!=version:return dict(status='review')
    if commit!=ref['commit'] or not exists or not prev['ok'] or prev['fact']!=commit or prev['version']!=version:return dict(status='investigate')
    if ref['config']!=capacity({})['config'] or ref['slots']!=capacity({})['slots']:return dict(status='review')
    source=basis(False)
    if not source or source['adr']!=ref['adr'] or source['contract']!=version:return dict(status='review')
    if q.get("live"):
        g=read(BD/"graph.json")
        if g!=ref["graph"] or snapshot(g):return dict(status="investigate")
        for k in g["tasks"].values():
            if json.loads(bd("show",k,"--json"))[0]["status"]!="closed":return dict(status="investigate")
    return dict(status='reused',commit=commit)
if __name__=='__main__':
    data=json.load(sys.stdin)
    if data.get('op')=='build':answer=build(data)
    elif data.get('op') in ('plan','retry','freeze','manual'):answer=plan(data.get('live',False),data.get('scope','pair'),data)
    elif data.get('op')=='trial':answer=run(data)
    elif data.get('op')=='probe':answer=probe(data)
    elif data.get('op') in ('apply','verify'):answer=single(data)
    else:answer=replay(data)
    print(json.dumps(answer))
