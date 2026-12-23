"""Внешние проверки М10..М16. Запускайте только в своём доверенном учебном проекте."""
from pathlib import Path
from contextlib import contextmanager, closing
import json, hashlib, re, secrets, sqlite3, sys, tempfile, os, time, math

SKILL='harness/skills/inspect-build/SKILL.md'
SPEC='specs/001-cancel-build/spec.md'
PROFILES='short tools disabled restored'.split()
INPUTS={
    10:['m10.py','harness/agent.py','hermes_io.py'],
    11:['m11.py','harness/runner.py','AGENTS.md',SKILL]+['harness/profiles/'+p+'.json' for p in PROFILES],
    12:['m12.py','hindsight_io.py'],
    13:['m13.py','policies/ci.rego','policies/ci_test.rego'],
    14:['m14.py','infra/limits.json','ollama_io.py'],
    15:['m15.py','ops.py'],
    16:['m16.py','harness/patches.py','harness/comparison.py','client/protocol.json','client/request.py','tests/client_test.py','team.json'],
}

def read(p):
    return json.loads(p.read_text(encoding='utf-8'))

def sha(b):
    return hashlib.sha256(b).hexdigest()

def fingerprint(project,base,path,body,role='student',build='',expected=None):
    data=[(project/'project.id').read_text().strip(),role,'write',path,base,body,build,expected]
    return sha(json.dumps(data,ensure_ascii=False,separators=(',',':')).encode())

def result(observed,**components):
    return dict(observed=observed,components=components)

def service(c):
    return 'live' if c.live else 'alternative'

@contextmanager
def copy_ci(c,memory=True):
    """Только файлы коммита и отдельный снимок CI. Исходная очередь остаётся нетронутой."""
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/'copy'
        c.run('git','clone','-q','--no-local','--',c.project,p)
        (p/'var').mkdir(exist_ok=True)
        with closing(sqlite3.connect((c.project/'var/ci.db').as_uri()+'?mode=ro',uri=True)) as src:
            with closing(sqlite3.connect(p/'var/ci.db')) as dst:src.backup(dst)
        (p/'var/instance').write_text(secrets.token_hex(6))
        if memory and (c.project/'var/memory.db').exists():
            with closing(sqlite3.connect((c.project/'var/memory.db').as_uri()+'?mode=ro',uri=True)) as src:
                with closing(sqlite3.connect(p/'var/memory.db')) as dst:src.backup(dst)
        yield p

def trace(c,n,job,stop,calls,cwd=None):
    f=(cwd or c.project)/'var/actions.jsonl'
    before=f.stat().st_size if f.is_file() else 0
    data=c.api(n,job,cwd=cwd)
    c.need(data['stop']==stop and data['calls']==calls,f"Поручение {job}. Ожидалась остановка {stop}, вызовов {calls}. Получено {data['stop']}, вызовов {data['calls']}, трасса {data['trace']}.")
    rows=data['trace']
    c.need(data['steps']==len(rows) and sum(r['executed'] is True for r in rows)==calls,'Сверьте число шагов и выполненных инструментов.')
    c.need(f.exists() and f.stat().st_size>before,'Нет нового события в var/actions.jsonl.')
    recent=[json.loads(line) for line in f.read_bytes()[before:].splitlines()]
    last=recent[-1]
    c.need(data.get('attempt') and recent[0].get('event')=='start' and recent[0]['attempt']==data['attempt']==last['attempt'],'Свяжите начало запроса и его результат до первого вызова модели.')
    c.need(data['model_calls']==(len(rows) if data['mode']=='live' else 0),'Сопоставьте число обращений с выбором в каждом шаге.')
    if data['stop']!='finish':c.need(not data['can_propose'] and not data.get('proposal'),'Остановленный запрос не даёт основания для отмены.')
    c.need(all(last[k]==data[k] for k in ('trace','stop','calls','context','rules')),'Трасса на диске расходится с ответом.')
    if data['mode']=='live':
        for row in rows:
            c.need(len(set(row['choices']))>=2 and json.loads(row['receipt']['body'])['action']==row['action'] and row['receipt']['usage']['completion_tokens']>0,'Нужен реальный выбор между действиями с результатом модели.')
    return data

def agent(c):
    c.need(set(c.get(9,'adr.json')['cases'])=={'C1','C2','C3'},'Восстановите решение М09.')
    hypo=c.get(7,'hypothesis.json')
    expected=[r['id'] for r in hypo['timeline']['pilot'] if 'cancelled' in r]
    c.need('run-42' in expected and c.get(8,'contract.json')['expected']['C3']['proof']=='same','Проверьте кандидата М07 и повтор М08.')
    before=c.api(1,dict(op='list'))
    known=trace(c,10,dict(id='run-42'),'finish',1)
    c.need(known['mode']==('live' if c.live else 'rules') and known['state']=='queued','Сверьте режим выбора действий и состояние run-42.')
    c.need([a['action'] for a in known['trace']]==['read','finish'] and known['trace'][0]['id']=='run-42','Проверьте выполнение read перед finish.')
    c.need('README.md' in known['sources'] and re.fullmatch('[a-f0-9]{64}',known['context']),'Потерян источник М05 или версия контекста М04.')
    c.need(known['trace'][0]['revision']=='r2' and known['trace'][0]['state_version']==1 and known.get('can_propose') is True,'Сверьте состояние и ревизию М06.')
    proposal=known['proposal']
    c.need(all(proposal[k]==known['trace'][0][k] for k in ('id','revision','state_version')) and proposal['reason'].strip() and
           proposal['contract']==sha((c.project/SPEC).read_bytes()) and proposal['adr']==sha((c.project/'architecture/ADR.md').read_bytes()),
           'Укажите основание, ревизию, версию состояния, ADR и контракт.')
    for job in [dict(id='run-44'),dict(id='run-45'),dict(id='run-42',expected=2)]:
        check=trace(c,10,dict(job,live=False),'finish',1)
        c.need(not check['can_propose'] and not check.get('proposal'),'Сохраните актуальную ревизию, соседнюю ветку и изменённую версию.')
    trace(c,10,dict(live=False,id='run-42',offline_ci=True),'unavailable',1)
    trace(c,10,dict(live=False,id='run-42',script=[dict(action='read',argument='run-43')]),'denied',0)
    trace(c,10,dict(live=False,id='run-42',limit=0),'budget',0)
    trace(c,10,dict(live=False,id='run-42',script=['delete']),'denied',0)
    trace(c,10,dict(live=False,id='run-42',script=['read','read']),'stalled',1)
    with copy_ci(c) as p:
        rev='x-'+secrets.token_hex(4)
        ids=['run-'+secrets.token_hex(4) for _ in range(2)]
        with closing(sqlite3.connect(p/'var/ci.db')) as db:
            for i,run in enumerate(ids):
                db.execute("INSERT INTO runs(id,branch,revision,state) VALUES(?,'main',?,'queued')",(run,rev))
                db.commit()
                r=trace(c,10,dict(revision=rev,live=c.live),'clarify' if i else 'finish',1 if i else 2,p)
                c.need(sorted(r['trace'][0]['ids'])==sorted(ids[:i+1]),'Проверьте список запусков по ревизии в CI.')
                if not i:c.need(r['trace'][1]['id']==run and r['state']=='queued','После единственного совпадения нужен запрос состояния через М06.')
                else:c.need(r['state'] is None and r['trace'][-1]['action']=='clarify','Два совпадения требуют уточнения пользователя.')
            # Новый запуск устаревает только после другого поступления той же правки.
            db.execute("UPDATE runs SET revision=? WHERE id=?",('v-'+secrets.token_hex(4),ids[1]))
            db.commit()
            fresh=trace(c,10,dict(id=ids[0],live=False),'finish',1,p)
            c.need(fresh['can_propose'] and fresh['proposal']['id']==ids[0],'Пересчитайте кандидатов по текущим поступлениям М07.')
            db.execute("UPDATE runs SET state='running',state_version=2 WHERE id=?",(ids[0],))
            db.commit()
            taken=trace(c,10,dict(id=ids[0],live=c.live),'finish',1,p)
            c.need(taken['state']=='running' and not taken['can_propose'] and taken['attempt']!=fresh['attempt'],'Условие М09 не допускает отмену после захвата.')
    c.need(c.api(1,dict(op='list'))==before,'Чтение изменило очередь.')
    c.save('trace.json',known)
    return result(dict(exact='read',single='read',two='clarify',no_steps='budget',repeat='stalled'),Hermes=service(c),MCP='local')

def harness(c):
    c.need(c.get(10,'trace.json')['stop']=='finish','Восстановите цикл М10.')
    observed={}
    original=c.get(10,'trace.json')
    instructions='\n'.join((c.project/f).read_text().strip() for f in ('AGENTS.md',SKILL))
    for k,out,count in zip(PROFILES,['budget','budget','denied','finish'],[1,0,0,1]):
        job=dict(profile=k,id='run-42',skill='inspect-build',live=c.live and k=='restored')
        if k=='disabled':job['script']=['read']
        d=trace(c,11,job,out,count)
        c.need(d['rules']==sha(instructions.encode()),'Проверьте сборку AGENTS.md и SKILL.md и хеш инструкций.')
        c.need(d['trace'][0]['action']=='read','Отказ должен соответствовать явной попытке чтения.')
        if k=='restored':c.need(d['mode']==('live' if c.live else 'rules') and d['state']=='queued','Восстановите чтение CI.')
        c.need(d['attempts']==1 and d['model_calls']>=0 and bool(d['model_calls'])==job['live'],'Сверьте число попыток инструмента и обращений к модели.')
        profile=read(c.project/'harness/profiles'/f'{k}.json')
        c.need(all(d['applied'][key]==profile[key] for key in ('allow','steps','tools')),'Сравните запрошенные и действующие лимиты профиля.')
        if k=='restored':
            c.need(d['attempt']!=original['attempt'] and d['proposal']==original['proposal'],'В новом сеансе восстановите исходное предложение М10.')
            observed['proposal']=d['proposal']
        observed[k]=[out,count]
    control=trace(c,11,dict(id='run-42',profile='restored',live=False,script=['read']),'finish',1)
    c.need(control['attempts']==1 and not control['model_calls'],'Контроль с тем же script должен выполнить одно чтение без модели.')
    with copy_ci(c) as p:
        path=p/'harness/profiles/restored.json'
        profile=read(path)
        profile.update(allow=['list'])
        path.write_text(json.dumps(profile))
        trace(c,11,dict(profile='restored',id='run-43',script=['read'],live=False),'denied',0,p)
    c.save('profiles.json',observed)
    return result(observed,Harness='local',Hermes=service(c))

def verify(n,c):return globals()[['agent','harness','memory','policy','capacity','worker','team'][n-10]](c)

def memory(c):
    c.need(c.get(11,'profiles.json')['disabled']==['denied',0],'Восстановите профиль М11.')
    journal={i['id']:i for line in (c.project/'var/knowledge.jsonl').read_text().splitlines() if line.strip() for i in [json.loads(line)]}
    keys=['M01','M03','M07','M08','M09','M11']
    for k in keys:
        note=journal.get(k,{})
        c.need(note.get('fact') and note.get('source') and note.get('version'),f'Нужен вывод, источник и версия {k} в журнале.')
        c.need(note['version']==sha((c.project/note['source']).read_bytes()),'Обновите источник решения '+k+'.')
    first=c.api(12,dict(op='import'),timeout=540)
    second=c.api(12,dict(op='import',live=False))
    c.need(first['backend']==('Hindsight' if c.live else 'SQLite') and all(k in first['ids'] for k in keys),'Проверьте банк и шесть обязательных источников.')
    c.need(first['versions']==second['versions'],'Повторная загрузка создала дубликат.')
    if c.live:c.api(12,dict(op='stop'))
    adr=c.api(12,dict(op='recall',id='M09'))
    c.need(adr['ok'] and all(adr[k]==journal['M09'][k] for k in ('fact','version','source')),'После остановки нужна актуальная версия ADR.')
    denied=c.api(12,dict(op='recall',id='M09',project='other-'+secrets.token_hex(4)))
    c.need(not denied['ok'] and not denied.get('fact'),'Чужой банк прочитал решение проекта.')
    id='observe-'+secrets.token_hex(5)
    for i,(fact,decision) in enumerate([('running','review'),('queued','confirmed')],1):
        save=c.api(12,dict(op='remember',id=id,source='ci.get_build/run-42',fact=fact,version=str(i)))
        c.need(save['ok'] and save['versions']==second['versions']+i,'Сохраните обе версии наблюдения по одному ключу.')
        fresh=c.api(12,dict(op='reconcile',id=id,build='run-42'))
        c.need(fresh['decision']==decision and fresh['before']==fact and fresh['state']=='queued','Сравните последнюю запись с новым чтением М06.')
    outage=c.api(12,dict(op='reconcile',id=id,build='run-42',offline_ci=True,live=False))
    c.need(outage.get('before')=='queued' and outage['state'] is None and outage['decision']=='investigate','При недоступной CI сохраните прежнее наблюдение отдельно от неизвестного состояния.')
    contract=c.api(12,dict(op='recall',id='M08'))
    c.need(contract['ok'] and contract['version']==sha((c.project/SPEC).read_bytes()),'Сверьте правило повтора с М08.')
    with copy_ci(c) as p:
        c.api(1,dict(op='claim',id='run-42',t=101),cwd=p)
        changed=c.api(12,dict(op='reconcile',id=id,build='run-42',live=False),cwd=p)
        c.need(changed['decision']=='review' and changed['before']=='queued' and changed['state']=='running','После захвата дайте агенту новое чтение М06.')
        source=p/'architecture/ADR.md'
        source.write_bytes(source.read_bytes()+b'\n')
        expired=c.api(12,dict(op='recall',id='M09',live=False),cwd=p)
        c.need(not expired['ok'] and not expired.get('fact') and expired.get('reason')=='stale','Сравните версию решения с файлом после изменения.')
    c.save('memory.json',dict(project=first['project'],adr=adr['version'],contract=contract['version'],ids=keys))
    return result(dict(imported=keys,foreign=False,old='review',fresh='confirmed'),Hindsight=service(c),SQLite='local',Reflect='missing')

def policy(c):
    c.need(c.get(12,'memory.json')['adr'],'Проверьте источник решения.')
    rev=secrets.token_hex(7)
    grant=c.project/'var/grants.jsonl'
    def lines(p):return p.read_bytes() if p.exists() else b''
    decisions=c.project/'var/decisions.jsonl'
    cases=[(dict(action='read',approved=''),True),
           (dict(action='read',tool='ci.get_build',id='run-42',target='/build/run-42'),True),
           (dict(action='read',tool='ci.get_build',id='run-42',target='/build/run-43'),False),
           (dict(subject='author',target='tests/client_test.py'),False),
           (dict(subject='tester',target='client/request.py'),False),
           (dict(state_version=2,expected=1),False),({},True),(dict(approved=''),False),
           (dict(revision='other'),False),(dict(approved='',revision=''),False),
           (dict(subject='guest'),False),(dict(project='other'),False),
           (dict(target='notes.txt'),False),(dict(tool='logs'),False),
           (dict(action='publish'),False),(dict(outage=True),False)]
    for q,allowed in cases:
        args=dict(action='write',revision=rev,approved=rev,probe=True)
        args.update(q)
        old,offset=lines(grant),len(lines(decisions))
        d=c.api(13,args)
        entries=lines(decisions)[offset:].splitlines()
        c.need(len(entries)==1,'В var/decisions.jsonl нужна одна запись на проверку.')
        verdict=json.loads(entries[0])
        c.need(all(verdict[k]==args[k] for k in ('revision','action')) and all(verdict[k]==d[k] for k in ('allow','reason')),'Сверьте журнал решений с фактическим входом и ответом политики.')
        c.need(d['allow'] is allowed and d.get('reason'),f'Разберите решение для {args}. Ожидалось allow={allowed}.')
        if not q.get('outage'):c.need(d['engine']==('opa' if c.live else 'table'),'Нет решения выбранного механизма политики.')
        else:c.need(d['reason']=='unavailable','Отличайте потерю ответа от запрета по правилу.')
        new=lines(grant)
        if allowed and args['action']=='write':
            c.need(new.startswith(old) and json.loads(new[len(old):])['revision']==rev,'Нужна ровно одна запись по разрешённой версии.')
        else:c.need(new==old,'Обнаружена запись при отказе или чтении.')
    offset=len(lines(decisions))
    trace(c,11,dict(id='run-42',live=False,profile='restored',script=['read']),'finish',1)
    c.need(any(r['action']=='read' and r['allow'] is True for r in map(json.loads,lines(decisions)[offset:].splitlines())),'Нет вызова политики из Harness при чтении М11.')
    body=json.dumps({'id':'run-42','nonce':secrets.token_hex(4)})
    base=c.run('git','rev-parse','HEAD').strip()
    proof=c.get(12,'memory.json')
    proposal=c.get(11,'profiles.json')['proposal']
    c.need(all(proof[k]==proposal[k] for k in ('adr','contract')),'Уточните предложение по текущему источнику.')
    approved=fingerprint(c.project,base,'client.json',body,'student',proposal['id'],proposal['state_version'])
    corrupt=[dict(body=body+' '),dict(expected=2),dict(target='other.json'),dict(outage=True),dict(bank='foreign'),
             dict(build='run-43'),dict(project='other'),dict(subject='author'),dict(base='f'*len(base))]
    for changes in corrupt+[{}]:
        uid=secrets.token_hex(10)
        data=dict(op='preview',target='client.json',build='run-42',expected=1,body=body,attempt=uid,approved=approved)
        verdict=c.api(13,dict(data,**changes))
        dest=c.project/'var/patches'/uid
        c.need(verdict['allow'] is (not changes),'Проверьте байты и версию перед записью.')
        if not changes:c.need((dest/'client.json').read_bytes()==body.encode(),'Записанное предложение не совпадает с просмотренным.')
        else:c.need(not dest.exists() or not list(dest.iterdir()),'Отказ не должен создавать правку.')
    with copy_ci(c) as p:
        path=p/'architecture/ADR.md'
        path.write_bytes(path.read_bytes()+b'\n')
        d=c.api(13,dict(data,live=False),cwd=p)
        c.need(not d['allow'] and not (p/'var/patches'/uid/'client.json').exists(),'Проверьте источник решения М09 перед записью.')
    c.save('policy.json',dict(cases=len(cases),writes=1,adr=proof['adr'],contract=proof['contract'],preview=approved))
    return result(dict(cases=len(cases),writes=1),OPA=service(c))


def overlaps(intervals):
    return max(a for a,b in intervals)<min(b for a,b in intervals)

def capacity(c):
    cfg=read(c.project/'infra/limits.json')
    limit=cfg['operator_limit']
    c.need(limit in (1,2),'Допускается один либо два одновременных запуска.')
    for pool,tokens in [(2303,4096),(2304,4096),(2687,4096),(2688,4096),(2700,8192),(1920+secrets.randbelow(900),2048)]:
        kv=tokens*98304//1048576
        expected=min(limit,(pool-1920)//kv)
        d=c.api(14,dict(pool_mib=pool,tokens=tokens,schedule=True))
        c.need((d['weights_mib'],d['kv_mib'],d['slots'])==(1024,kv,expected),f'Проверьте расчёт слотов при {pool} МиБ и {tokens} токенах.')
        c.need(d['route']==('local' if expected else 'stop'),'Маршрут должен учитывать доступную память.')
        if expected:
            spans=d['intervals']
            c.need(len(spans)==2 and all(a<b for a,b in spans) and overlaps(spans)==(expected==2),'Проверьте реальные интервалы двух исполнителей и семафор.')
    for extras,ok in [({},True),({'quality_ok':False},False),({'public':False},False),({'cost_ok':False},False),({'alternate':False},False)]:
        args=dict(available=False,public=True,alternate=True)
        args.update(extras)
        c.need(c.api(14,args)['route']==('alternate' if ok else 'stop'),'Проверьте разрешение резервного маршрута, стоимость и качество.')
    sample='trace-'+secrets.token_hex(5)
    m=c.api(14,dict(measure=True,sample=sample),timeout=460)
    c.need(m['config']==sha((c.project/'infra/limits.json').read_bytes()) and m['sample']==sample and
           all(m['params'][k]==cfg[k] for k in ('tokens','reserve_mib')),'Свяжите замер с действующим профилем и новым контрольным входом.')
    c.need(m['slots']==limit and m['host']['cpu'] and m['host']['disk_free'],'Запишите параметры машины и активного профиля.')
    if c.live:
        c.need(m['mode']=='live' and m['model']=='qwen3.5:4b' and m['digest'] and m['size']>0 and len(m['single'])==len(m['pair'])==2,'Нет измерений модели.')
        for r in m['single']+[x['sample'] for x in m['pair']]:
            c.need(0<r['first_ms']<=r['client_ms'] and r['tokens_per_second']>0 and r['load_ms']>=0 and type(r['correct']) is bool,'Нужен ответ с измерением задержек и оценкой качества.')
            c.need(r['sample']==sample and r['correct']==(r['proposal']==dict(trace=sample,source='ci',event='build_finished')),'Проверьте ответ модели на свежем контрольном входе.')
        c.need(any(r['correct'] for r in m['single']) and all(r['sample']['correct'] for r in m['pair']),'Снизьте лимит или исправьте калибровочный запрос, затем заново измерьте пригодное качество.')
        c.need(all(abs(r['wait_ms']-(r['start']-r['queued'])*1000)<.1 and r['wait_ms']>=0 for r in m['pair']),'Ожидание слота считают до начала обращения к модели.')
        c.need(overlaps([(r['start'],r['finish']) for r in m['pair']])==(limit==2),'Число одновременных запросов не соответствует профилю.')
    else:c.need(m['mode']=='fixture' and m['examples_ms'],'Отмечайте учебные длительности отдельно от живых запросов.')
    c.save('capacity.json',m)
    return result(dict(slots=m['slots'],mode=m['mode'],pool=cfg['pool_mib']),Ollama='live' if c.live else 'replay',Scheduler='local')

def worker(c):
    c.need(c.get(13,'policy.json')['writes']==1,'Повторите контроль действия в М13.')
    key='job-'+secrets.token_hex(6)
    proof=c.get(13,'policy.json')
    c.need(all(proof[k]==c.get(12,'memory.json')[k] for k in ('adr','contract')),'Повторите политику с текущим решением.')
    preview=c.api(15,dict(op='plan',build='run-42',key=key))
    body=json.dumps(dict(build='run-42',key=key),sort_keys=True)
    base=c.run('git','rev-parse','HEAD').strip()
    approved=fingerprint(c.project,base,'client.json',body,'student','run-42')
    c.need(preview['body']==body and preview['base']==base and preview['revision']==approved,'Подтвердите байты задания М15 на текущем коммите.')
    job=dict(key=key,approved=approved,build='run-42')
    p=c.project/'var/jobs'/key/'client.json'
    c.need(c.api(15,dict(job,approved='old'))['status']=='denied' and not p.exists(),'Старая подпись не даёт разрешения на запись.')
    for change in (dict(approved=key),dict(build='run-43'),dict(approved=proof['preview']),dict(outage=True),dict(bank='foreign')):
        c.need(c.api(15,dict(job,**change))['status']=='denied' and not p.exists(),'Ключ, старая проба и чужой банк не дают права на новое задание.')
    started=int(time.time())-1
    d=c.api(15,dict(job,crash=True))
    c.need(d['status']=='lost' and read(p)==dict(key=key,build='run-42'),'Имитируйте обрыв после сохранения client.json.')
    if c.live:
        guard=d['probe']
        cid=guard['container']
        c.need(re.fullmatch('[a-f0-9]{64}',cid) and guard['readonly'] and guard['memory']==134217728 and guard['pids']==40 and
               guard['network']=='none' and guard['mounts']==['/copy'] and 'ALL' in guard['caps'] and guard['user'].split(':')[0] not in ('0','root','') and
               any(x.startswith('no-new-privileges') for x in guard['options']),'Проверьте ограничения пробного контейнера по docker inspect.')
        events=c.run('docker','events','--since',started,'--until',int(time.time())+1,'--filter','container='+cid,'--format','{{json .}}',timeout=15)
        c.need(any(r.get('Action')=='start' and r['Actor']['ID']==cid and r['Actor']['Attributes'].get('image')==guard['image'] for r in map(json.loads,events.splitlines())),
               'В событиях Docker нет запуска контейнера этой попытки.')
        c.need(guard['networks']==['lo'] and guard['socket'] is guard['visible'] is guard['root'] is False,'Проверьте изоляцию каталога, корня, сети и Docker socket.')
    def identity():return (p.stat().st_ino,p.stat().st_mtime_ns,p.read_bytes())
    original=identity()
    for payload,status in [(job,'recovered'),(job,'verified'),(dict(job,build='run-43'),'conflict')]:
        c.need(c.api(15,payload)['status']==status and identity()==original,'Проверьте тело поручения и сохранность файла до повтора.')
    def ops(*a,**kw):return json.loads(c.run(sys.executable,'-B','ops.py',*a,**kw))
    c.need(ops('doctor')['ci'] and ops('doctor')['memory'],'Нет локальных данных М01 и М12.')
    c.need(not ops('status')['running'],'Остановите учебный стенд через dev.py down перед проверкой.')
    try:
        for i in range(2):
            c.need(json.loads(c.cli('up'))['running'] and ops('status')['runs']>0,'Нужен живой ответ запущенной службы.')
    finally:ops('down')
    c.need(not ops('status')['running'],'Служба не остановилась.')
    with tempfile.TemporaryDirectory() as d:
        archive=Path(d)/'backup.zip'
        fresh=(Path(d)/'restored').resolve()
        b=ops('backup',archive)
        c.need(b['sha256']==sha(archive.read_bytes()),'Сверьте контрольную сумму архива.')
        restored=ops('restore',archive,fresh)
        c.need(restored['head']==b['head']==c.run('git','rev-parse','HEAD',cwd=fresh).strip(),'Восстановлена другая ревизия.')
        c.need((fresh/p.relative_to(c.project)).read_bytes()==original[-1],'Не восстановлен файл исполнителя.')
        recovered=c.api(15,dict(job,live=False),cwd=fresh)
        adr=c.api(12,dict(op='recall',id='M09',live=False),cwd=fresh)
        c.need(adr['ok'] and adr['version']==proof['adr'] and adr['project']!=c.get(12,'memory.json')['project'],'Проверьте восстановленное решение и отдельное имя банка.')
        c.need(recovered['status']=='verified','Копия потеряла контрольную точку.')
        c.run(sys.executable,'-B','ops.py','restore',archive,fresh,ok=False)
        (fresh/p.relative_to(c.project)).unlink()
        c.need(c.api(15,dict(job,live=False),cwd=fresh)['status']=='conflict' and not (fresh/p.relative_to(c.project)).exists(),'Память об успехе без файла требует расследования.')
    if c.live:
        try:
            status=ops('up','--live',timeout=540)
            c.need(status['call'] and status['attempt'] and status['adr']==c.get(12,'memory.json')['adr'],'Проверьте путь Harness, политика, MCP, память.')
        finally:ops('down','--live',timeout=100)
    c.save('worker.json',dict(recovery='recovered',adr=proof['adr'],contract=proof['contract'],scope='container' if c.live else 'process'))
    return result(dict(recovery='recovered',retry='verified',mismatch='conflict',restore='verified'),Docker='live' if c.live else 'missing',Process='local',Backup='local')


def team(c):
    spec=c.get(8,'contract.json')
    c.need(set(spec['cases'])=={'C1','C2','C3'} and spec['key']=='key','Проверьте договор М08.')
    limits=c.get(14,'capacity.json')
    slots=limits['slots']
    c.need(c.get(15,'worker.json')['recovery']=='recovered','Восстановите исполнителя М15.')
    rec=read(c.project/'team.json')
    version=sha((c.project/SPEC).read_bytes())
    c.need(rec['contract']==version and rec['slots']==slots,'Изменились договор или число слотов. Повторите ревью.')
    original=c.get(10,'trace.json')['proposal']
    c.need(original['id'] in [item['id'] for item in c.get(7,'hypothesis.json')['candidates']] and
           spec['expected']==read(c.project/'specs/001-cancel-build/expected.json'),'Единый вход М07 и М08 потерян.')
    for item in (original,c.get(9,'adr.json')['note'],c.get(11,'profiles.json')['proposal'],
                 c.get(12,'memory.json'),c.get(13,'policy.json'),c.get(15,'worker.json')):
        c.need(item.get('adr',item.get('version'))==rec['adr'] and item.get('contract',version)==version,'Сверьте ADR и контракт между М09 и М16.')
    c.need(sha((c.project/'architecture/ADR.md').read_bytes())==rec['adr'] and
           rec['config']==limits['config']==sha((c.project/'infra/limits.json').read_bytes()),'Изменился профиль или правило захвата.')
    base,commit,heads=(rec[k] for k in ('base','commit','heads'))
    c.need(len(heads)==len(set(heads))==2 and all(re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})',x) for x in [base,commit,*heads]),'Укажите полные идентификаторы коммитов и обе вершины.')
    def git(*args):return c.run('git',*args).strip()
    git('merge-base','--is-ancestor',commit,'HEAD')
    c.need('m16.py' in git('ls-tree','--name-only',base,'--','m16.py').splitlines(),'Перед созданием веток зафиксируйте m16.py в общем коммите.')
    protocol='client/protocol.json'
    c.need(git('rev-parse',heads[0]+':'+protocol)!=git('rev-parse',heads[1]+':'+protocol),'Создайте различающиеся версии общего описания протокола.')
    c.need(isinstance(json.loads(git('show',commit+':'+protocol)),dict),'Разрешите пересечение в общем описании протокола.')
    c.need(git('merge-base',*heads)==base,'Ветки должны начинаться с общего зафиксированного коммита.')
    for h,name in zip(heads,('client/request.py','tests/client_test.py')):
        git('merge-base','--is-ancestor',h,commit)
        paths=set(git('diff','--name-only',base,h).splitlines())
        c.need(name in paths and paths<={name,'client/protocol.json'},'Ветка изменила чужие файлы либо не содержит свой результат.')
        c.need(git('rev-parse',commit+':'+name)==git('rev-parse','HEAD:'+name),'В HEAD оказался другой файл. Проведите повторное ревью.')
        changes=git('log','--format=%H',base+'..'+h,'--',name).splitlines()
        c.need(len(changes)==1 and git('diff','--name-only',changes[0]+'^',changes[0])==name,'Поместите правку агента в отдельный коммит, отдельно от учебного конфликта протокола.')
    graph=rec['graph']
    c.need(graph['waves']==[['client','test'],['test'],['merge']],'Работа merge требует два результата.')
    if c.live:c.need(graph.get('version') and len(set(graph['tasks'].values()))==3,'Нужен журнал Beads для трёх задач.')
    c.need(graph.get('done')==['client','test','merge'],'Проверьте запись о завершении всех работ.')
    if c.live:c.save('beads.json',beads(c,graph,[*heads,commit]))
    attempts=set()
    decisions=[json.loads(line) for line in (c.project/'var/decisions.jsonl').read_text().splitlines() if line.strip()]
    actions=[json.loads(line) for line in (c.project/'var/actions.jsonl').read_text().splitlines() if line.strip()]
    study=validate_study(c,rec,actions)
    c.save('comparison.json',study)
    for label,workers in ([('serial',1)] if slots>1 and next(x['accepted'] for x in rec['experiment']['attempts'] if x['variant']=='serial') else [])+[('pair',slots)]:
        trial=rec[label]
        jobs=trial['jobs']
        c.need(trial['ms']>0 and sorted(r['role'] for r in jobs)==['author','tester'],'Измерьте оба назначения.')
        spans=[(r['start'],r['finish']) for r in jobs]
        c.need(all(a<b for a,b in spans) and overlaps(spans)==(workers==2),'Проверьте фактические границы заданий при разном числе слотов.')
        for r in jobs:
            c.need(r['contract']==version and r['mode']==('live' if c.live else 'replay'),'Повторите задания на этой версии договора в выбранном режиме.')
            idx=0 if r['role']=='author' else 1
            path=['client/request.py','tests/client_test.py'][idx]
            c.need(r['path']==path and r['attempt'] and r['attempt'] not in attempts and r['task']==graph['tasks'][['client','test'][idx]],'Свяжите новое поручение с работой в графе.')
            attempts.add(r['attempt'])
            rev=fingerprint(c.project,base,path,r['body'],r['role'])
            c.need(rev==r['revision'] and r['body'].strip() and r['duration_ms']>0,'Не совпадают просмотренные данные.')
            c.need(r['model_attempts'][-1]['ok'] and r['model_calls']==(len(r['model_attempts']) if c.live else 0),'Сохраните все попытки.')
            history=[e for e in actions if e.get('attempt')==r['attempt']]
            c.need([e['receipt'] for e in history]==[a['receipt'] for a in r['model_attempts']],'Сверьте историю поручения с фактическими ответами.')
            if c.live:
                receipt=r['model_attempts'][-1]['receipt']
                c.need(receipt['at'] and receipt['usage']['completion_tokens']>0 and json.loads(receipt['body'])['body']==r['body'],'Ответ агента расходится с правкой.')
            if label=='pair':
                c.need((c.project/path).read_bytes()==r['body'].encode() and git('hash-object',path)==git('rev-parse',heads[idx]+':'+path),'Проверьте след агента до коммита.')
                c.need(any(e.get('attempt')==r['attempt'] and e.get('target')==path and e.get('revision')==e.get('approved')==rev and e.get('allow') and e.get('engine')==('opa' if c.live else 'table') for e in decisions),'Нет одобрения на применённую правку агента.')
    c.run(sys.executable,'-B','-c',"import runpy;runpy.run_path('tests/client_test.py',run_name='__main__')")
    run,key='run-'+secrets.token_hex(5),secrets.token_hex(5)
    program="import sys,json;from client.request import request;print(json.dumps([request(*sys.argv[1:]) for _ in range(2)]))"
    actual=json.loads(c.run(sys.executable,'-B','-c',program,run,key))
    c.need(actual==[dict(build=run,key=key)]*2,'Повтор должен сохранить тот же ключ и номер запуска.')
    before=git('rev-parse','HEAD')
    body='probe-'+secrets.token_hex(4)
    approved=fingerprint(c.project,before,'client/request.py',body,'author')
    for permitted in (False,True):
        uid='check-'+secrets.token_hex(5)
        dest=c.project/'var/patches'/uid
        out=c.api(16,dict(op='probe',attempt=uid,body=body if permitted else body+' ',approved=approved))
        c.need(out['slots']==slots and out['status']==('written' if permitted else 'denied'),'Перед исполнением проверьте отдельно право на запись и наличие слота.')
        if permitted:c.need((dest/'draft').read_bytes()==body.encode(),'Проверка М16 требует переноса согласованных байтов через М15.')
        else:c.need(not dest.exists(),'Свободный слот не разрешает запись.')
    with copy_ci(c) as p:
        cfg=p/'infra/limits.json'
        cfg.write_text(json.dumps(dict(read(cfg),pool_mib=0)))
        stopped=c.api(16,dict(op='probe',attempt=uid,body=body,approved=approved,live=False),cwd=p)
        c.need(stopped['status']=='budget' and not (p/'var/patches'/uid).exists(),'При нуле слотов запретите запуск независимо от одобрения.')
    ok=c.api(16,dict(op='recover'))
    c.need(ok['status']=='reused' and ok['commit']==commit,'Подтвердите уже существующий коммит через Git и М12.')
    for q,r in [(dict(contract=secrets.token_hex(32)),'review'),(dict(commit='0'*len(commit)),'investigate')]:
        c.need(c.api(16,dict(q,op='recover',live=False))['status']==r,'Отличайте потерю подтверждения от новой версии или отсутствующего коммита.')
    with copy_ci(c,memory=False) as p:
        fake='0'*len(commit)
        (p/'team.json').write_text(json.dumps(dict(rec,commit=fake)))
        c.api(12,dict(op='remember',id='M16',fact=fake,version=version,source='team.json',live=False),cwd=p)
        absent=c.api(16,dict(op='recover',live=False),cwd=p)
        c.need(absent['status']=='investigate','Память и отчёт согласованы, но коммита нет в Git. Повторять запись нельзя.')
        (p/'team.json').write_text(json.dumps(rec))
        agreement=p/SPEC
        agreement.write_bytes(agreement.read_bytes()+b'\n')
        c.need(c.api(16,dict(op='recover',live=False),cwd=p)['status']=='review','Сравните актуальный договор на диске с просмотренным.')
    c.need(before==git('rev-parse','HEAD'),'Повтор создал новый коммит.')
    data=dict(commit=commit,sequential_ms=rec['serial']['ms'],parallel_ms=rec['pair']['ms'] if slots==2 else None,slots=slots,heads=heads,contract=version,experiment=rec['experiment'])
    method,record=orca(c,rec)
    c.save('team.json',dict(data,orca=record))
    return result(dict(commit=commit,slots=slots,experiment=study,orca=record),Git='local',Beads=service(c),Hermes=service(c),Orca=method,Parallel='local' if slots>1 else 'missing')

def beads(c,graph,commits):
    """Отдельный клиент читает состояние Beads, минуя m16.py."""
    folder=(c.project/'var/beads').resolve()
    c.need(folder==c.project/'var/beads' and (folder/'.beads').resolve()==folder/'.beads','Нужен собственный граф проекта.')
    env=dict(PATH=os.environ['PATH'],HOME=str(folder),BEADS_DIR=str(folder/'.beads'),BD_NO_DAEMON='1',
             BD_NO_UPDATE_CHECK='1',BEADS_NO_UPDATE_CHECK='1',LANG='en_US.UTF-8',GIT_CONFIG_NOSYSTEM='1',
             GIT_CEILING_DIRECTORIES=str(folder.parent))
    def query(*args):return c.run('bd',*args,'--no-daemon',cwd=folder,env=env,timeout=45).strip()
    version=query('version')
    c.need('0.47.1' in version and graph.get('version')==version,'Сверьте установленную версию bd с версией графа.')
    keys=graph['tasks']
    c.need(set(keys)=={'client','test','merge'} and len(set(keys.values()))==3,'Нужны три разные карточки Beads.')
    out={}
    for task,commit in zip(('client','test','merge'),commits):
        key=keys[task]
        c.need(re.fullmatch('[a-zA-Z0-9._-]+',key) and not key.startswith('-'),'Недопустимый номер задачи.')
        row,=json.loads(query('show',key,'--json'))
        c.need(row['id']==key and row['status']=='closed' and row.get('close_reason')==commit,
               'Проверьте фактическое закрытие карточки '+key+' коммитом '+commit+'.')
        deps={e['id'] for e in row.get('dependencies',[]) if e['dependency_type']=='blocks'}
        c.need(deps==({keys['client'],keys['test']} if task=='merge' else set()),'Граф в Beads расходится с зависимостями merge.')
        out[task]=dict(id=key,dependencies=sorted(deps),commit=commit,closed=row['closed_at'])
    c.need(not set(keys.values()).intersection(r['id'] for r in json.loads(query('ready','--json'))),'Проверьте завершение интеграции в Beads.')
    return dict(version=version,observed=out)

def orca(c,rec):
    entry=rec.get('orca',{})
    missing=dict(status='open',method='none',version=None,proof=False,reason='Нет наблюдения из штатного интерфейса Orca')
    if not entry or entry.get('method')=='none':
        return 'missing',dict(missing,reason=entry.get('reason') or missing['reason'])
    c.need(entry['method']=='manual' and entry.get('version') and entry.get('session') and entry.get('observation'),
           'Для ручной проверки Orca нужны версия, сеанс и наблюдение из интерфейса.')
    ids=entry['heads']
    c.need(len(ids)==2 and len(set(ids))==2 and not set(ids).intersection(rec['heads']),'В Orca сравните две альтернативы на другом входе.')
    c.need(all(re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}',s) for s in [entry['base'],*ids]),'Сверьте коммиты опыта Orca.')
    alternatives=[]
    for head in ids:
        c.need(c.run('git','rev-parse',head+'^').strip()==entry['base'] and
               c.run('git','diff','--name-only',entry['base'],head).splitlines()==['examples/label.json'],
               'Дайте обоим сеансам одну базу и одну задачу с файлом examples/label.json.')
        raw=c.run('git','show',head+':examples/label.json')
        alternatives.append(dict(commit=head,passed=json.loads(raw)==dict(build=entry['build'],status='queued'),hash=sha(raw.encode())))
    c.need(any(r['passed'] and r['commit']==entry['chosen'] and r['hash']==entry['digest'] for r in alternatives),
           'Сверьте результат на одном тесте и байты выбранной правки Orca.')
    return 'manual',dict(status='reported',method='manual',version=entry['version'],session=entry['session'],
                         proof=False,alternatives=alternatives,reason='В Git проверены предложения. Участие Orca подтверждает наблюдатель.')

def independent(c,files,run,key,new):
    """Одинаковый внешний опыт для уже просмотренных комплектов."""
    with tempfile.TemporaryDirectory() as d:
        folder=Path(d)
        for name in ('client/request.py','tests/client_test.py'):
            path=folder/name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(files[name].encode())
        check="""import sys,json
sys.path.insert(0,'.')
from client.request import request
run,k,new=sys.argv[1:]
lost=request(run,k)
retry=request(run,k)
fresh=request(run,new)
print(json.dumps([lost,retry,fresh]))
"""
        observed=json.loads(c.run(sys.executable,'-IB','-c',check,run,key,new,cwd=folder,timeout=15))
        c.need(observed==[dict(build=run,key=k) for k in (key,key,new)],'Клиент изменил ключ при потере ответа или не принял новый ключ.')
        test="""import sys,runpy
sys.path.insert(0,'.')
import client.request as module
original=module.request
seen=set()
def wrong(build,key):
    result=original(build,key)
    if (build,key) in seen:result['key']=key+'-changed'
    seen.add((build,key))
    return result
if sys.argv[1]=='wrong':module.request=wrong
try:runpy.run_path('tests/client_test.py',run_name='__main__')
except AssertionError:print('detected')
else:print('passed')
"""
        result=[c.run(sys.executable,'-IB','-c',test,mode,cwd=folder,timeout=15).strip() for mode in ('valid','wrong')]
        c.need(result==['passed','detected'],'Нужен независимый тест. Подмена ключа при повторе той же операции должна его сломать.')

def validate_study(c,rec,actions):
    s=rec['experiment']
    expected=['manual','single','serial']+(['parallel'] if rec['slots']==2 else [])
    c.need(s['order']==expected and s['chosen']==expected[-1] and s['controls']==['new','lost','wrong'],
           'Сначала ручная попытка, затем один агент и пара. Два слота дают отдельный запуск пары.')
    c.need(s['base']==rec['base'] and s['contract']==rec['contract'] and s['live']==c.live and s['slots']==rec['slots'] and
           s['model']=='qwen3.5:4b' and s['seconds']>0 and s['budget']>=2,'Сверьте базу, спецификацию, модель и бюджет до начала сравнения.')
    packet=read(c.project/'var/study/packet.json')
    c.need(all(s[k]==v for k,v in packet.items()) and
           sha(json.dumps({k:v for k,v in packet.items() if k!='packet'},ensure_ascii=False,sort_keys=True).encode())==s['packet'],
           'Проверьте исходную запись freeze. Пакет после появления ответов изменять нельзя.')
    c.need({'specs/001-cancel-build/expected.json','specs/001-cancel-build/tasks.md','architecture/ADR.md','infra/limits.json','harness/profiles/restored.json'}<=set(s['sources']),
           'Зафиксируйте ожидания, задания, решение, лимиты и профиль в пакете.')
    for path,version in s['sources'].items():
        f=(c.project/path).resolve()
        c.need(f.is_relative_to(c.project) and sha(f.read_bytes())==version and
               c.run('git','rev-parse',s['base']+':'+path)==c.run('git','hash-object',path),
               'Изменён вход опыта М16. Вернитесь к зафиксированному пакету '+path+'.')
    c.need(not c.run('git','ls-tree','--name-only',s['base'],'--','client/request.py','tests/client_test.py').strip(),
           'Базовый коммит уже содержит результат.')
    attempts=s['attempts']
    c.need([a['variant'] for a in attempts[:len(expected)]]==expected and all(a['variant']==s['chosen'] for a in attempts[len(expected):]),
           'Проверьте порядок попыток и сохранность отклонённых комплектов.')
    last=s['frozen']
    complete=c.live
    identifiers=set()
    run,key,new=['check-'+secrets.token_hex(7) for _ in range(3)]
    passed=[]
    for a in attempts:
        variant=a['variant']
        c.need(a['attempt'] and a['attempt'] not in identifiers and all(a[k]==s[k] for k in ('base','contract','packet','model','budget','seconds')),
               'Для каждой попытки нужен новый номер и общий исходный пакет.')
        identifiers.add(a['attempt'])
        c.need(last<=a['started']<=a['finished'],'Сверьте очередность измерений. Ручная попытка должна завершиться первой.')
        last=a['finished']
        c.need(type(a['accepted']) is bool and (a['accepted']!=bool(a['reason'])) and
               all(type(a[k]) in (int,float) and math.isfinite(a[k]) and a[k]>=0 for k in ('work','wait','review','repair','compute_ms','elapsed_ms')),
               'Запишите исход, причину отказа, длительности и отдельные затраты на повтор.')
        c.need(a['timing'] in ('recorded','unmeasured'),'Отличайте наблюдение от отсутствующих данных.')
        if a['timing']!='recorded':complete=False
        if variant=='manual':
            c.need(a['compute_ms']==0 and a['mode'] in ('manual','control') and not a.get('jobs'),'Ручной вариант выполняет один человек.')
            if a['mode']=='control':
                c.need(not a['accepted'] and a['timing']=='unmeasured' and not a['files'],'Контроль без человека не является принятой ручной работой.')
                complete=False
            else:
                c.need(a['learning'].strip() and a['work']>0 and a['timing']=='recorded','Укажите активное время и влияние предшествующего опыта.')
        else:
            jobs=a['jobs']
            roles=['single'] if variant=='single' else ['author','tester']
            c.need([j['role'] for j in jobs]==roles and a['mode']==('live' if c.live else 'replay'),
                   'Один агент возвращает два файла в одном ответе. Пара работает в двух отдельных сеансах.')
            c.need(sum(j['model_calls'] for j in jobs)<=s['budget'],'Превышен общий бюджет обращений к модели.')
            duration=0
            for j in jobs:
                for k in ('attempt','isolation'):
                    c.need(j[k] and j[k] not in identifiers,'Изолируйте рабочие данные и сеансы исполнителей.')
                    identifiers.add(j[k])
                rows=j['model_attempts']
                history=[e for e in actions if e.get('attempt')==j['attempt']]
                c.need(j['contract']==s['contract'] and j['mode']==a['mode'] and rows and j['model_calls']==(len(rows) if c.live else 0)
                       and rows==[{k:e[k] for k in r} for e,r in zip(history,rows)] and len(history)==len(rows),'Проверьте журнал и все обращения агента.')
                for entry in rows:
                    c.need(entry['ms']>=0,'Проверьте длительность отклонённого вызова.')
                    if entry.get('error'):complete=False
                    elif c.live:
                        receipt=entry['receipt']
                        c.need(receipt['model']==s['model'] and receipt['usage']['completion_tokens']>0 and receipt['at'],'Сверьте модель, время и полученные токены.')
                    duration+=entry['ms'] if c.live else 0
                if a['accepted']:
                    c.need(rows[-1]['ok'],'Комплект содержит непринятую правку.')
                    if c.live:
                        actual=json.loads(rows[-1]['receipt']['body'])
                        c.need(actual['body']==j['body'] and (variant!='single' or actual['test']==j['test']),'Ответ модели отличается от сравниваемого комплекта.')
            c.need(math.isclose(a['compute_ms'],duration),'В стоимость должны войти все обращения, включая отклонённые.')
            c.need(a['files']=={'client/request.py':jobs[0]['body'],'tests/client_test.py':jobs[-1]['test' if variant=='single' else 'body']},
                   'Сверьте оба исходных файла с ответом их авторов.')
        if a['accepted']:
            c.need(0<a['elapsed_ms']<=s['seconds']*1000,'Проверьте единый лимит времени для принятых работ.')
            independent(c,a['files'],run,key,new)
            passed.append(a['attempt'])
    complete=complete and all(any(a['accepted'] for a in attempts if a['variant']==v) for v in expected)
    c.need(s['comparable'] is complete and bool(s['reasons'])!=complete,'Отложите сравнение при неполном опыте и укажите причину.')
    for tag in ('serial','pair'):
        variant=s['chosen'] if tag=='pair' else 'serial'
        candidate=next(a for a in reversed(attempts) if a['variant']==variant)
        c.need(candidate['jobs']==rec[tag]['jobs'] and rec[tag]['ms']==candidate['elapsed_ms'],'Для интеграции использован другой опыт.')
    c.need(attempts[-1]['accepted'] and all((c.project/p).read_bytes()==body.encode() for p,body in attempts[-1]['files'].items()),
           'До передачи в М17 повторите и примите работу пары.')
    return dict(checked=passed,comparable=complete,reasons=s['reasons'],controls=s['controls'],order=s['order'],chosen=s['chosen'])
