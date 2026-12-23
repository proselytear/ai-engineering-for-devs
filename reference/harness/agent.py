from pathlib import Path
import json,os,sqlite3,sys,subprocess,hashlib,time,secrets

def api(n,payload):
    raw=subprocess.check_output([sys.executable,'-B',f'm{n:02d}.py'],input=json.dumps(payload),
                                text=True,timeout=240)
    return json.loads(raw)

def offer(prompt,options=None,*,bundle=False):
    from hermes_io import hermes
    r=hermes(os.environ['HERMES_PYTHON'],os.getenv('HERMES_SOURCE'),prompt,options,bundle=bundle)
    if not r['success'] or r['tools'] or not isinstance(r.get('proposal'),dict):
        raise ValueError('Hermes не предложил допустимое действие')
    return r

def decide(prompt,options,live):
    if not live:return options[0]
    return offer(prompt,options)['proposal'].get('action')

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def agent(job,config=None,instructions=''):
    from m03 import cycle
    from m07 import candidates
    from app.cancel import eligible
    cfg=config or {'steps':4,'tools':2,'allow':['list','read']}
    cfg=dict(cfg,steps=min(cfg['steps'],job.get('limit',cfg['steps']),4),tools=min(cfg['tools'],2))
    live=job.get('live',False)
    attempt=secrets.token_hex(12)
    Path('var').mkdir(exist_ok=True)
    def log(data):
        with open('var/actions.jsonl','a') as f:f.write(json.dumps(data,ensure_ascii=False)+'\n')
    log(dict(attempt=attempt,event='start',id=job.get('id'),revision=job.get('revision')))
    adr='architecture/ADR.md'
    spec='specs/001-cancel-build/spec.md'
    hits=api(5,dict(query='очередь',live=False))['hits']
    fragments=[]
    for hit in hits[:2]:
        if hit['version']!=digest(hit['path']):raise ValueError('Обновите индекс М05')
        fragments.append(str(hit['text'])[:250])
    context=api(4,dict(question=job.get('question','Проверь, ожидает ли сборка отмены'),
                       fragments=fragments+[Path(adr).read_text()[:250]],
                       limit=4096,reserve=256,live=False))['prompt']
    policy_required=Path('policies').exists() or Path('m13.py').exists()
    script=iter([] if live else job.get('script',[]))
    model_calls=0
    proposal=None
    def choose(options,obs):
        nonlocal model_calls
        run,state,ids=obs['id'],obs['state'],obs['possible_ids']
        if not live:
            action='finish' if state else 'read' if run else 'list' if ids is None else 'clarify'
            return next(script,action),{}
        prompt=(instructions+'\n'+context+
                '\nGoal: inspect the CI job. Only the observation below gives the current state. ')
        if state is not None or (not run and ids is not None):
            prompt+=('Choose finish for a known build ID with any observed state, including queued. Choose clarify if there are multiple unresolved IDs or no matching IDs. '
                     'Observation: '+json.dumps({'id':run,'state':state} if state is not None else {'possible IDs':ids}))
        else:
            prompt+=('Choose read to retrieve state by a supplied build ID. Choose list to look up IDs by revision only. '
                     'Observation: '+json.dumps({'build ID':run} if run else {'revision':job['revision']}))
        model_calls+=1
        out=offer(prompt,options)
        return out['proposal'].get('action'),dict(choices=options,receipt=out['receipt'])
    def execute(action,arg):
        nonlocal proposal
        rule=dict(action='read',revision=job.get('revision','head'),approved='',live=live,attempt=attempt)
        with sqlite3.connect('file:var/ci.db?mode=ro',uri=True) as db:
            if action=='read':
                snapshot=db.execute('SELECT revision, state_version FROM runs WHERE id=?',(arg,)).fetchone()
                if not snapshot:return dict(error='clarify')
                if job.get('revision',snapshot[0])!=snapshot[0]:return dict(error='denied')
                rule.update(id=arg,target='/build/'+arg,tool='ci.get_build',revision=snapshot[0],state_version=snapshot[1])
            if policy_required and not api(13,rule)['allow']:return dict(error='denied')
            if action=='list':
                return dict(ids=sorted(r[0] for r in db.execute('SELECT id FROM runs WHERE revision=?',(arg,))))
        result=api(6,dict(tool='ci.get_build',args={'id':arg},live=live,offline_ci=job.get('offline_ci',False)))
        if result.get('error'):return dict(error='unavailable')
        if result.get('id')!=arg or (result.get('revision'),result.get('state_version'))!=snapshot:return dict(error='clarify')
        rows=api(1,dict(op='list'))['rows']
        candidate=next((x for x in candidates(rows) if x['id']==arg),None)
        expected=job.get('expected',snapshot[1])
        if candidate and candidate['revision']==result['revision'] and eligible(candidate,expected) and eligible(result,expected):
            proposal=dict(id=arg,revision=result['revision'],state_version=expected,
                          reason='Более новая ревизия той же правки уже в очереди. Захвата ещё не было.',
                          adr=digest(adr),contract=digest(spec))
        return {key:result[key] for key in ('id','state','revision','state_version','call')}
    data=cycle(job,choose,execute,cfg)
    if data['stop']!='finish':proposal=None
    data.update(model_calls=model_calls,mode='live' if model_calls else 'rules',applied=cfg,
                sources=[x['path'] for x in hits]+[adr,spec],context=hashlib.sha256(context.encode()).hexdigest(),
                rules=hashlib.sha256(instructions.encode()).hexdigest(),attempt=attempt,
                can_propose=proposal is not None,proposal=proposal)
    log(data)
    return data
