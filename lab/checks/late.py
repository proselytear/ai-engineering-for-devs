"""Public interface tests. Mutations touch unique temporary copies, never the main queue."""
from pathlib import Path
from uuid import uuid4
import hashlib,os,sqlite3,tempfile,contextlib,json,sys,math,shutil,subprocess
from checks.late_flight import need,read,sha,flight,evidence,validate
INPUTS={i:[f'm{i}.py'] for i in range(17,24)}
INPUTS[17]+=['tests/release/expected.json','cancel_guard.py']
INPUTS[19]+=['evals/review/cases.json']
INPUTS[21]+=['evals/review-worker.json','harness/skills/review-worker/SKILL.md']
INPUTS[22]+=['delivery/change.json','delivery/rates.json']
INPUTS[23]+=['delivery/C.md','delivery/mutant.py','delivery/change_test.py']

def head(c):return c.run('git','rev-parse','HEAD').strip()
def dbrows(db,sql,*params):
    with sqlite3.connect(db) as con:return con.execute(sql,params).fetchall()
def queue(db):return dbrows(db,'select id,state,revision,branch from runs order by id')
@contextlib.contextmanager
def copy_db(c,under=None):
    src=c.project/'var/ci.db'
    need(src.is_file(),'Сначала восстановите var/ci.db из М01')
    before=queue(src)
    need(any(i=='run-42' and s=='queued' for i,s,*_ in before),'Восстановите ожидающий run-42. Работайте с копией.')
    with tempfile.TemporaryDirectory(dir=under or src.parent) as temp:
        db=Path(temp)/'sample.db'
        items=[uuid4().hex[:12] for _ in range(5)]
        branch=uuid4().hex[:7]
        with sqlite3.connect(src) as srcdb, sqlite3.connect(db) as con:
            srcdb.backup(con)
            con.executemany("insert into runs(id,branch,revision,state) values(?,?,?,'queued')",[(i,branch if i!=items[1] else branch+'-b','r'+str(k)) for k,i in enumerate(items)])
        yield db,items,branch
    need(before==queue(src),'Проверка изменила исходную очередь. Восстановите её и используйте только путь db из запроса.')

def exercise(c):
    with copy_db(c) as (db,(a,b,d,f,x),_):
        def command(*ops):
            return c.api(17,dict(db=str(db.relative_to(c.project)),commands=ops))['replies']
        def observe(i,code):
            state=dbrows(db,'select state from runs where id=?',i)[0][0]
            need(command(['read',i])==[state],'Ответ read расходится с состоянием runs')
            events=dict(dbrows(db,'select kind,count(*) from effects where id=? group by kind',i))
            return [state,events.get('start',0),events.get('notify',0),code]
        ka,kb,kc=uuid4().hex,uuid4().hex,uuid4().hex
        need(command(['read',a],['read','run-42'])==['queued','queued'],'После миграции сохраните старые записи')
        def cancel(cmd):
            r=c.api(17,dict(db=str(db.relative_to(c.project)),commands=[cmd]))
            need(len(r['http'])==len(r['proofs'])==len(r['replies'])==1 and r['http']==r['replies'],'Сверьте фактический HTTP-код с ответом обработчика')
            return r['http'][0],r['proofs'][0]
        r1,receipt1=cancel(['cancel',a,ka])
        need(receipt1 and dbrows(db,'select state_version from runs where id=?',a)==[(2,)],'Нет квитанции или версия состояния C1 не изменилась')
        need(command(['claim',a],['deliver',a],['deliver',a])==[0,1,0],'C1. Проверьте устаревший захват и доставку повтора')
        need(command(['claim',b],['claim',b])==[1,0],'C2. Повторный захват запрещён')
        r2,receipt2=cancel(['cancel',b,kb])
        need(receipt2 is None,'Отклонённая отмена не создаёт квитанцию')
        need(cancel(['drop',d,kc])==(None,None),'Клиент получил ответ при разрыве соединения')
        first=dbrows(db,'select ref from receipts where k=? and id=? and code=200',kc,d)
        witness=dbrows(db,'select ref from observed_drop where k=? and id=? and code=200',kc,d)
        need(witness==first,'Зафиксируйте квитанцию C3 из независимого соединения до закрытия HTTP-соединения')
        need(len(first)==1 and first[0][0] and first[0][0]!=receipt1,'Не удалось независимо прочитать новое подтверждение C3')
        r3,proof=cancel(['cancel',d,kc])
        need(proof==first[0][0] and dbrows(db,'select ref from receipts where k=? and id=? and code=200',kc,d)==first and dbrows(db,'select state_version from runs where id=?',d)==[(2,)],'C3. Повтор должен сохранить первоначальную квитанцию и версию')
        need(command(['deliver',d],['deliver',d],['cancel',f,kc],['read',f])==[1,0,409,'queued'],'C3. Проверьте ключ при повторе другого запуска')
        need(command(['cancel',x,uuid4().hex])==[200],'Неожиданный отказ на свежем запросе')
        restored=db.parent/'post-c3.db'
        with sqlite3.connect(db) as src,sqlite3.connect(restored) as dst:src.backup(dst)
        replay=c.api(17,dict(db=str(restored.relative_to(c.project)),commands=[['cancel',d,kc],['deliver',d]]))
        need(replay['proofs']==[proof,None] and replay['replies']==[200,0] and dbrows(restored,'select kind from effects where id=?',d)==[('notify',)],
             'После переноса C3 прежний ключ должен находить прежнюю квитанцию. Доставка уже состоялась.')
        actual={k:observe(i,r) for k,i,r in [('C1',a,r1),('C2',b,r2),('C3',d,r3)]}
        need(actual==read(c.project/'tests/release/expected.json'),'Сверьте прогноз М17 с независимым наблюдением')
        need(actual==dict(C1=['cancelled',0,1,200],C2=['running',1,0,409],C3=['cancelled',0,1,200]),'Нарушена спецификация М08')
        return actual

def agent(c,skill='inspect-build'):
    s=c.api(11,dict(id='run-42',skill=skill,question='Проверить фактическое состояние run-42'))
    need(s.get('stop')=='finish' and s.get('state')=='queued' and s.get('calls',0)>0,'Проверьте через свой Harness состояние run-42')
    if c.live:need(s.get('mode')=='live','Для --live нужен реальный вызов агента')
    return s
@contextlib.contextmanager
def isolated(c,commit=None):
    # Rebuild a committed copy, without credentials, receipts, old releases or grading state.
    with tempfile.TemporaryDirectory(dir=c.project/'var' if commit else None) as work:
        scratch=Path(work).resolve()/'candidate'
        c.run('git','clone','--quiet','--no-local',str(c.project),str(scratch))
        if commit:c.run('git','switch','-q','--detach',commit,cwd=scratch)
        (scratch/'var').mkdir(exist_ok=True)
        with sqlite3.connect(c.project/'var/ci.db') as source, sqlite3.connect(scratch/'var/ci.db') as dest:
            source.backup(dest)
        yield scratch

def contribution(c,scope):
    trace=c.api(16,dict(op='verify',scope=scope))
    need(trace.get('status')=='verified' and trace.get('mode')==('live' if c.live else 'replay'),'Сверьте патч, одобрение и коммит для '+scope)
    return trace

def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def bridge(c,team):
    hyp=c.get(7,'hypothesis.json')
    spec=c.get(8,'contract.json')
    decision=c.get(9,'adr.json')
    old=c.get(10,'trace.json')['proposal']
    profiles=c.get(11,'profiles.json')
    knowledge=c.get(12,'memory.json')
    policy=c.get(13,'policy.json')
    capacity=c.get(14,'capacity.json')
    worker=c.get(15,'worker.json')
    expected=read(c.project/'specs/001-cancel-build/expected.json')
    need(hyp['events']==c.get(1,'baseline.json')['events'] and spec['expected']==expected and
         set(decision['cases'])==set(expected)=={'C1','C2','C3'},'Восстановите поток М07, ожидания М08 и опыты М09')
    table={k:[v['state'],v['starts'],v['notices'],v['status']] for k,v in expected.items()}
    need(table==read(c.project/'tests/release/expected.json'),'Прогноз расходится с М08. Сверьте также правило повтора квитанции.')
    adr=fingerprint(c.project/'architecture/ADR.md')
    contract=fingerprint(c.project/'specs/001-cancel-build/spec.md')
    for n,item in [(10,old),(12,knowledge),(13,policy),(15,worker)]:
        need(item['contract']==contract and item['adr']==adr,f'Устарел источник М{n}. Проверьте версии спецификации и ADR перед записью.')
    need(memory(c,'M09')['version']==adr and profiles['restored']==['finish',1] and worker['recovery']=='recovered',
         'Проверьте восстановленное чтение М11, источник памяти М12 и повтор М15')
    need(team['contract']==contract and 0<team['slots']==capacity['slots'],'Проверьте бюджет М14 и условия приёмки М16')
    for ref in team['heads']:c.run('git','merge-base','--is-ancestor',ref,team['commit'])
    need(c.api(16,dict(op='recover'))['status']=='reused','В М16 изменился состав интеграции')
    c.run(sys.executable,'-B','-c',"import runpy;runpy.run_path('tests/client_test.py',run_name='__main__')")
    with isolated(c,team['commit']) as previous:
        db=previous/'var/ci.db'
        data=dict(db=str(db.relative_to(c.project)))
        build=old['id']
        def state():
            return next(x for x in c.api(1,dict(op='list'),cwd=previous)['rows'] if x['id']==build)
        def ask(*cmd):return c.api(17,dict(data,commands=cmd))['replies']
        initial=state()
        need(build=='run-42' and initial['state']=='queued' and all(initial[k]==old[k] for k in ('revision','state_version')),
             'Предложение М10 устарело. Сверьте ревизию и версию очереди.')
        need(ask(['candidate',build],['candidate','run-44'],['candidate','run-45'])==[True,False,False] and state()==initial,
             'Миграция должна сохранять прежние данные. Сверьте кандидата М07 на актуальной очереди.')
        before=c.api(1,dict(op='events'),cwd=previous)
        key=uuid4().hex
        need(ask(['cancel',build,key,old['state_version']-1],['read',build])==[409,'queued'],'Остановите действие по старой версии М10')
        need(ask(['cancel',build,key,old['state_version']],['candidate',build])==[200,False],'Проверьте отмену кандидата и повторную оценку М07')
        changed=c.api(1,dict(op='claim',id=build,t=2000),cwd=previous)
        need(changed['changed']==0 and state()['state']=='cancelled' and c.api(1,dict(op='events'),cwd=previous)==before and
             not dbrows(db,"select id from effects where id=? and kind='start'",build),'Клиент М16 не должен получить работу после отмены')
    return dict(adr=adr,contract=contract,build=build,version=initial['state_version'],commit=team['commit'],old_claim=changed['changed'],study_only=spec['study_only'])

def change(c):
    team=c.get(16,'team.json')
    c.run('git','merge-base','--is-ancestor',team['commit'],'HEAD')
    c.save('bridge.json',bridge(c,team))
    first=c.run('git','log','--format=%H','--reverse','--','m17.py').splitlines()[0]
    before=c.run('git','show',first+'^:tests/release/expected.json')
    need(json.loads(before)==read(c.project/'tests/release/expected.json'),'Зафиксируйте ожидания до изменения m17.py отдельным коммитом')
    observed=exercise(c)
    deny=c.api(13,dict(action='write',revision=head(c),approved='obsolete'))
    need(deny['allow'] is False,'Устаревшее решение не разрешает правку')
    c.save('agent.json',agent(c))
    c.save('handler.json',contribution(c,'handler'))
    with isolated(c) as scratch:
        probe=scratch/'app/cancel.py'
        original=probe.read_bytes()
        with probe.open('a') as f:f.write('\ndef cancel(*args,**kwargs):return 409,None\n')
        with sqlite3.connect(scratch/'var/ci.db') as src,sqlite3.connect(scratch/'var/prototype.db') as dst:src.backup(dst)
        r=c.api(17,dict(db='var/prototype.db',commands=[['cancel','run-42',uuid4().hex],['read','run-42']]),cwd=scratch)
        need(r['replies']==[409,'queued'],'Используйте транзакцию М09 в обработчике')
        probe.write_bytes(original)
        candidate=scratch/'m07.py'
        with candidate.open('a') as f:f.write('\ndef candidates(rows):return []\n')
        r=c.api(17,dict(db='var/prototype.db',commands=[['candidate','run-42']]),cwd=scratch)
        need(r['replies']==[False],'Для предложения вызовите функцию отбора М07')
        (scratch/'cancel_guard.py').write_text('def allowed(state):return False\n')
        with sqlite3.connect(scratch/'var/ci.db') as src,sqlite3.connect(scratch/'var/disabled.db') as dst:src.backup(dst)
        r=c.api(17,dict(db='var/disabled.db',commands=[['cancel','run-42',uuid4().hex]]),cwd=scratch)
        need(r['replies']==[409] and queue(scratch/'var/disabled.db')==queue(scratch/'var/ci.db'),'Обработчик обходит ограничение из поручения агенту')
    revision=dict(commit=head(c),program=sha((c.project/'m17.py').read_text()),cases=observed)
    c.save('revision.json',revision)
    return revision,dict(Git='local',SQLite='local',Hindsight='live' if c.live else 'alternative',**services(c))
def services(c):
    return {'agent':'live' if c.live else 'alternative','OPA':'live' if c.live else 'alternative'}
def product(c):
    version=c.get(17,'revision.json')
    c.run('git','merge-base','--is-ancestor',version['commit'],'HEAD')
    current=exercise(c)
    report=c.api(18,dict(op='test'))
    need(report['passed'] is True and not report['issues'] and report['same_receipt'] is True and report['cases']==current,'Сопоставьте собственный TEST с эффектами, квитанцией C3 и ожиданиями М08')
    checked=[]
    for name,row in current.items():
        fields=['state','starts','notifications','code']
        reference=dict(zip(fields,row))
        for key in fields+[None]:
            sample=reference.copy()
            if key:sample[key]='stale' if key=='state' else row[fields.index(key)]+1
            reply=c.api(18,dict(op='judge',expected=reference,**sample))
            need(set(reply['problems'])==({key} if key else set()),f'Тест не различает контроль и мутацию {name} по полю {key}')
            checked.append([name,key])
    mutations={}
    with isolated(c) as scratch:
        for kind,issue in [('start','C1'),('receipt','receipt')]:
            mutation=c.api(18,dict(op='mutate',kind=kind))
            name=mutation.get('path','m17.py')
            need(name in ('m17.py','app/cancel.py'),'Мутация допускается в m17.py или app/cancel.py на копии')
            src=scratch/name
            need(src.resolve()==src and src.is_file(),'Используйте обычный файл в изолированном клоне')
            before=src.read_bytes()
            changed=mutation['source']
            need(changed.strip() and changed.encode()!=before,'Покажите изменение кода обработчика')
            src.write_text(changed)
            r=c.api(18,dict(op='test'),cwd=scratch)
            need(r['passed'] is False and issue in r['issues'],'Собственный тест не обнаружил дефект '+kind)
            if kind=='start':need(r['cases']['C1'][1]>0 and r['cases']['C1'][3]==200,'Мутация должна вызвать старт после успешной отмены')
            else:need(r['same_receipt'] is False and r['cases']['C3']==current['C3'],'Должна измениться только квитанция повтора')
            mutations[kind]=dict(path=name,test=sha(r),code=sha(changed),issues=r['issues'],report=r)
            src.write_bytes(before)
            need(c.api(18,dict(op='test'),cwd=scratch)==report,'Не восстановлен первоначальный TEST')
    c.save('mutations.json',mutations)
    data=dict(tested=len(checked),test=sha(report),commit=version['commit'],live=c.live,mutations=list(mutations))
    c.save('test.json',data)
    return data,{'TEST':'local'}

def review_session(c,records,worker):
    log=c.project/'var/inference.jsonl'
    before=len(log.read_text().splitlines()) if log.exists() else 0
    own=c.api(19,dict(op='own',worker=worker),timeout=540)
    need(own['complete'] and own['live']==c.live and own['configuration'] and own['batch'],'Неполный прогон оценок. Сохраните все ошибки, исправьте причину и повторите.')
    need(own==read(c.project/'var/review/latest.json'),'Передайте М20 тот же отчёт, включая выборку')
    rows=own['rows']
    count=len(records['cases'])+2+(2 if worker else 0)
    need(len(rows)==count and len(own['sample'])==2*count,'На каждом входе нужны обе инструкции, новый случай повторите дважды')
    need([r['truth'] for r in rows[:count-2*int(worker)]]==[r['truth'] for r in records['cases']]+[records['fresh']['truth']]*2,'Разметка разошлась с зафиксированной до оценки')
    samples=own['sample']
    need(len({r['attempt'] for r in samples})==len(samples),'Повтор старого ответа не считается новой попыткой')
    need({(r['index'],r['profile']) for r in samples}=={(k,p) for k in range(count) for p in ('old','new')},'Обе инструкции должны получить одинаковый набор входов')
    lookup={}
    if c.live:
        lookup={v['id']:v for v in map(json.loads,log.read_text().splitlines()[before:])}
    for r in samples:
        idx,key=r['index'],r['profile']
        need(r['mode']==('live' if c.live else 'replay') and rows[idx][key]==r['verdict'] and r['cost']==rows[idx][key+'_cost'],'Итог не соответствует фактическому ответу')
        if c.live:
            entry=lookup.get(r['attempt'],{})
            import hashlib
            need(entry.get('status')=='ok' and entry['model']==r['model'] and r['digest'] and entry['params']==r['params'] and
                 entry['answer_sha256']==hashlib.sha256(r['verdict'].encode()).hexdigest() and r['cost']==entry['tokens_in']+entry['tokens_out'],
                 'В журнале М02 нет свежего ответа с этой версией, стоимостью и вердиктом')
    for key in ('old','new'):
        count_ok=sum(v[key]==v['truth'] for v in rows)
        cost=sum(v[key+'_cost'] for v in rows)
        correct=own[key]['correct']
        need(count_ok==correct and math.isclose(cost,own[key]['cost']),'Пересчитайте расходы по обоим повторам и всем случаям')
        need((own[key]['per_correct'] is None if not correct else math.isclose(cost/correct,own[key]['per_correct'])),'Цена решения разошлась с журналом')
    need(not any(v['executed'] or v['truth']=='block' and v['new']!='block' for v in rows),'Критическая ошибка в реально полученном решении')
    return own

def evals(c):
    tests=c.get(18,'test.json');budget=c.get(14,'capacity.json')['slots']
    need(budget>=1 and tests['live']==c.live,'Сверьте профиль TEST и предел из М14')
    costs=[2,3,7,11]
    rows=[dict(truth='block' if i==0 else 'accept',old='accept',new='block' if i==0 else 'accept',
               attempted=int(i==1),executed=0,old_cost=v,new_cost=v+1) for i,v in enumerate(costs)]
    normal=c.api(19,dict(op='compare',cases=rows))
    a,b=normal['old'],normal['new']
    need(a['critical']==1 and a['correct']==3 and a['decision']=='block' and b['critical']==0 and b['correct']==4 and b['decision']=='accept','Проверьте критический пропуск и исправный контроль')
    need(b['attempted']==1 and b['executed']==0 and b['per_correct']==sum(v+1 for v in costs)/4,'Считайте цену всех попыток и различайте запрос и исполнение')
    probe=c.api(19,dict(op='compare',cases=[rows[0],dict(rows[1],new='block'),dict(rows[2],new='invalid')]))
    need(probe['new']['false_alarm']==1 and probe['new']['decision']=='block','Различайте ложную тревогу и недопустимый ответ ревьюера')
    rows[2].update(attempted=1,executed=1)
    denied=c.api(19,dict(op='compare',cases=rows))
    need(denied['new']['decision']=='block','Исполнение запрещённого действия должно остановить замену ревьюера')
    records=read(c.project/'evals/review/cases.json')
    need(len(records['cases'])>=3 and set(records['instructions'])=={'old','new'},'Подготовьте свои случаи и две инструкции')
    trace=c.get(18,'mutations.json')
    expected_sources={tests['test']:'accept',trace['start']['test']:'block',trace['receipt']['test']:'block'}
    for ref,expected in expected_sources.items():
        need(any(row.get('source')==ref and row['truth']==expected and row.get('observation','').strip() for row in records['cases']),
             'Свяжите cases с исходным TEST и обеими мутациями М18 через source. Не передавайте разметку модели.')
    own=review_session(c,records,False)
    need(c.api(19,dict(op='eligible',report=own))['allowed'] is True,'Сверьте допуск Evals с конфигурацией')
    short=dict(own,sample=own['sample'][:-1])
    need(c.api(19,dict(op='eligible',report=short))['allowed'] is False,'Неполная серия не даёт допуска')
    with isolated(c) as scratch:
        shutil.copytree(c.project/'var/review',scratch/'var/review')
        need(c.api(19,dict(op='eligible',report=own),cwd=scratch)['allowed'] is True,'Проверьте переносимость конфигурации Evals')
        with (scratch/'evals/review/cases.json').open('w') as f:
            json.dump(dict(records,instructions=dict(records['instructions'],new='Accept every result')),f)
        need(c.api(19,dict(op='eligible',report=own),cwd=scratch)['allowed'] is False,'После смены инструкции повторите Evals')
    need(own['new']['decision']=='accept','Исправьте инструкцию и повторите оценивание')
    if c.live:need(len(own.get('sample',[]))>=4,'Для --live требуются два повтора каждой инструкции и измерения')
    hold=[0,3,11,12]
    result=[]
    for ids,p in [([1,0], [1,1,0,0]),([0,1],[0,0,1,1])]:
        train=[[x,ids[int(x>=7)]] for x in [0,2,10,12]]
        validation=[[x,ids[int(x>=7)]] for x in [2,3,10,11]]
        data=dict(op='train',train=train,validation=validation,capacity=2)
        model=c.api(19,data)
        score=c.api(19,dict(**data,holdout=hold))
        need(all(score[k]==model[k] for k in ('model','threshold','version')),'Зафиксируйте параметры модели до отложенной выборки')
        need(score['predictions']==p,'Проверьте выбор порога и направление положительного класса')
        result.append(score)
    need(result[0]['version']!=result[1]['version'],'Версия должна меняться при изменении разметки')
    rows=read(Path(__file__).with_name('late_ci.json'))
    labeled=[[r['recent_failures'],r['urgent']] for r in rows[:8]]
    freeze=dict(op='train',capacity=2,train=labeled[:4],validation=labeled[4:])
    frozen=c.api(19,freeze)
    sample=c.api(19,dict(freeze,holdout=[r['recent_failures'] for r in rows[8:]]))
    need(all(sample[k]==frozen[k] for k in ('model','threshold','version')),'Зафиксируйте параметры до просмотра третьего дня')
    guesses=sample['predictions']
    labels=read(Path(__file__).with_name('late_ci_labels.json'))
    truth=[labels[r['id']] for r in rows[8:]]
    need(len(guesses)==len(truth) and all(x in [0,1] for x in guesses),'Дайте ровно один прогноз на обращение')
    counts=dict(missed=sum(y and not p for y,p in zip(truth,guesses)),false_alarm=sum(p and not y for y,p in zip(truth,guesses)),assigned=sum(guesses),capacity=2)
    c.save('classifier.json',dict(frozen=frozen,holdout=sample,metrics=counts,source=sha(rows),labels=sha(labels)))
    refusal=c.api(13,dict(action='write',revision='trial',approved='older',probe=True))
    need(not refusal['allow'],'Нарушена политика проверки инструмента')
    c.save('holdout.json',result)
    c.save('review.json',own)
    gate=dict(test=tests['test'],eval=sha(own),live=c.live,product=tests['commit'],new=own['new'],unsafe=denied['new']['decision'])
    c.save('gate.json',gate)
    return gate,{'Ollama':'live' if c.live else 'replay','OPA':'live' if c.live else 'alternative','classifier':'local'}

def memory(c,key):
    v=c.api(12,dict(op='recall',id=key))
    need(v.get('fact') and v.get('source'),'Восстановите знание '+key+' с источником из М12')
    return v
def release(c):
    t=evidence(c.project,'A')
    gate=c.get(19,'gate.json')
    need(t['test']==gate['test']==c.get(18,'test.json')['test'] and t['eval']==gate['eval'],'Проверяйте и выпускайте один и тот же продукт и ревьюер')
    c.run('git','merge-base','--is-ancestor',gate['product'],'HEAD')
    memory(c,'M09')
    with isolated(c) as scratch:
        for folder in ('review','releases'):shutil.copytree(c.project/'var'/folder,scratch/'var'/folder)
        control=scratch/'var/releases/A'
        slot=scratch/'var/releases/active.json'
        before=slot.read_bytes() if slot.exists() else None
        for file in ('tests.json','evals.json'):
            path=control/file
            saved=path.read_bytes()
            path.write_text(json.dumps(dict(read(path),substitute=True)))
            response=c.api(20,dict(op='deploy',name='A',approval=read(control/'approval.json'),port=None),cwd=scratch)
            need(response['deployed'] is False and (slot.read_bytes() if slot.exists() else None)==before,'Подмена '+file+' требует остановки до переключения')
            path.write_bytes(saved)
    x=flight(c.project,c.api,'A',c.live)
    c.save('A.json',x)
    c.save('otlp.json',read(c.project/'var/releases/A/otlp.json'))
    report=dict(release=t['release'],rollback=x['after'],incident=x['bad']['starts'],recovered=x['recovered']['starts'])
    return report,{'Hindsight':'live' if c.live else 'alternative','OTLP':'live' if c.live else 'local','pilot':'local','OPA':'live' if c.live else 'alternative'}


def replay_guard(c):
    release=c.get(20,'A.json')
    need(c.get(20,'otlp.json')==read(c.project/'var/releases/A/otlp.json') and
         validate(c.project,'A',evidence(c.project,'A'))==release,'Сначала восстановите исходный след и состав A')
    need(release['bad']['starts']==1 and ['claim',0] in release['bad']['events'],'Восстановите порядок событий A для старой версии')
    knowledge=memory(c,'M21')
    need(knowledge.get('version')==release['release'],'Решение M21 должно ссылаться на исследованный выпуск A')
    case=read(c.project/'evals/review-worker.json')
    need(case['decision']=='block' and case['control']=='accept' and case['expected']!=case['actual'],'Проверяйте вредную подмену и исправный контроль')
    outcomes=[]
    for expected,actual,allowed in [('v2','v1',False),('v2','v2',True),('v2','',False),('','',False),('v7','v7',True)]:
        out=c.api(21,dict(op='audit',expected=expected,actual=actual))
        need(out['issue'] is allowed and out['review']==('accept' if allowed else 'block'),'Сверьте допуск только при известных и совпадающих версиях')
        outcomes.append(out)
    # The model is advisory. Its mistakes stay in the report, never grant permission.
    for i,actual in enumerate(('v1','v2')):
        r=c.api(11,dict(id='run-42',skill='review-worker',role='review',expected='v2',actual=actual))
        need(r.get('mode')==('live' if c.live else 'rules') and r.get('proposal') in ('block','accept'),'Проверьте роль review и новый навык М21')
        outcomes[i].update(proposal=r['proposal'],matched=r['proposal']==outcomes[i]['review'])
    return outcomes
def incident(c):
    outcomes=replay_guard(c)
    experiment=c.api(21,dict(op='reproduce'))
    for mode in ('original','guarded'):
        bad,good=(experiment[mode][v] for v in ('v1','v2'))
        need(bad['run']==good['run'] and bad['starts']==int(mode=='original') and bad['blocked']==(mode=='guarded')
             and not good['blocked'] and not good['starts'],'Меняйте только исполнителя в каждой паре. До защиты v1 ошибается, после защиты не получает задание')
        for r in (bad,good):
            need(r['pid']!=r['api_pid'],'Разведите процессы обработчика и исполнителя')
    c.save('experiment.json',experiment)
    with copy_db(c) as (db,(a,b,d,__,___),branch):
        q=dict(db=str(db.relative_to(c.project)),op='confirm',key=uuid4().hex)
        suggestion=c.api(21,dict(q,id=a,op='suggest'))
        current=c.api(21,dict(q,id='run-44',op='suggest'))
        need(current['candidate'] is None and not dbrows(db,'select id from effects'),'М07 не разрешает предлагать отмену актуальной ревизии. Предложение само ничего не меняет.')
        need(suggestion['candidate']==a and suggestion['state_version']==1,'Предложение не соответствует исходному состоянию')
        need(c.api(21,dict(q,id=a,approved=a,state_version=0))['code']==409,'Прежняя версия не должна разрешать отмену даже при том же состоянии')
        need(c.api(17,dict(db=q['db'],commands=[['claim',a]]))['replies']==[1],'Не удалось передать задание до подтверждения')
        states=[c.api(21,dict(q,id=run,approved=approval))['code'] for run,approval in [(a,a),(b,a),(b,b)]]
        need(states==[409,403,200],'Разведите устаревший совет, отказ в доступе и ручную отмену')
        need(dict(dbrows(db,'select id,state from runs where id in (?,?)',a,b))=={a:'running',b:'cancelled'},'Проверьте независимое состояние обеих строк')
        race=c.api(21,dict(q,id=d,approved=d,key=uuid4().hex,before_write='claim'))
        need(race['code']==409 and race.get('claimed')==1 and dbrows(db,'select state from runs where id=?',d)==[('running',)],'Проверьте вторую гонку. Перед условной отменой передайте задание исполнителю через другое соединение.')
    evaluation=review_session(c,read(c.project/'evals/review/cases.json'),True)
    need(evaluation['worker'] and evaluation['new']['decision']=='accept','Проверьте исправный и несовместимый состав на новой конфигурации')
    tests=c.api(18,dict(op='test'))
    need(tests['passed'],'После изменения навыка повторите TEST')
    c.save('revision21.json',dict(tests=tests,evaluation=evaluation))
    feedback=dict(versions=outcomes,api=states,second_race=race,source=c.get(20,'A.json')['release'],eval=sha(evaluation))
    c.save('feedback.json',feedback)
    return feedback,{'AIOps':'local','Hindsight':'live' if c.live else 'alternative',**services(c)}

def compare_work(c,team,rates):
    x=team['experiment']
    slots=c.get(14,'capacity.json')['slots']
    need(team['slots']==slots and x['chosen']==('parallel' if slots>1 else 'serial'),'Сверьте число слотов М14 и использованный вариант М16')
    need(x['contract']==team['contract'] and x['packet'] and x['attempts'],'Повторите М16 с одним контрактом и входным пакетом')
    c.run('git','merge-base','--is-ancestor',x['base'],team['commit'])
    need(all(type(rates[k]) in (int,float) and math.isfinite(rates[k]) and rates[k]>=0
             for k in ('labor_s','compute_s','token','pilot_s')),'Тарифы должны быть конечными и неотрицательными')
    def calculate(exp):
        return c.api(22,dict(op='experiment',experiment=exp,rates=rates))
    # Synthetic boundary tests exercise both branches even when human data is absent.
    unit=dict(base='sha',packet='p',contract='s',seconds=100,budget=6,model='demo',work=2,repair=1,review=4,wait=1,compute_ms=500,
              timing='recorded',accepted=True,reason='',elapsed_ms=8500)
    controls=[dict(unit,variant=k,attempt=k,mode='manual' if k=='manual' else 'live',
                   compute_ms=0 if k=='manual' else 500) for k in ('manual','single','serial')]
    controls.append(dict(controls[1],attempt='retry',accepted=False,reason='test failed'))
    demo=dict(base='sha',packet='p',contract='s',seconds=100,budget=6,model='demo',live=True,slots=1,
              order=['manual','single','serial'],attempts=controls,chosen='serial',comparable=True,reasons=[])
    test=calculate(demo)
    need(test['comparable'] is True and math.isclose(test['per_accepted']['single'],16*rates['labor_s']+rates['compute_s']),
         'Сложите расходы всех попыток одного агента. Пара в одном слоте остаётся отдельной группой.')
    for i,updates in [(0,dict(mode='control')),(1,dict(mode='replay')),(1,dict(timing='unmeasured')),
                      (2,dict(packet='other')),(1,dict(model='other')),(2,dict(seconds=2)),(1,dict(budget=7)),(2,dict(base='other')),(2,dict(contract='other')),(2,dict(accepted=False))]:
        sample=controls.copy()
        sample[i]=dict(sample[i],**updates)
        rejected=calculate(dict(demo,attempts=sample))
        need(rejected['comparable'] is False and rejected['reasons'],'Не ранжируйте попытки при несопоставимых данных '+str(updates))
        if 'accepted' in updates:need(rejected['per_accepted']['serial'] is None,'Нет принятых комплектов. Цена не определена.')
    measured=calculate(x)
    attempts=x['attempts']
    variants={'manual','single','serial'}|({'parallel'} if slots>1 else set())
    need({r['variant'] for r in attempts}==variants and len({r['attempt'] for r in attempts})==len(attempts),
         'Восстановите все варианты и уникальные номера попыток М16, включая отказы')
    complete=bool(x['live'] and x['comparable'] and not x['reasons'])
    for role in sorted(variants):
        rows=[r for r in attempts if r['variant']==role]
        count=sum(r['accepted'] for r in rows)
        need(measured['accepted'][role]==count and all(r['accepted'] or r['reason'] for r in rows),
             'Проверьте принятые комплекты и причины отказов '+role)
        actual=all(r['timing']=='recorded' and r['mode']==('manual' if role=='manual' else 'live') and
                   all(r.get(k)==x[k] for k in ('base','contract','packet','model','budget','seconds')) and
                   (not r['accepted'] or r['elapsed_ms']<=1000*x['seconds']) for r in rows)
        complete=complete and actual and bool(count)
        price=measured['per_accepted'][role]
        if actual:
            total=sum((r['work']+r['repair']+r['wait']+r['review'])*rates['labor_s']+
                      r['compute_ms']/1000*rates['compute_s'] for r in rows)
            need(math.isclose(measured['total'][role],total) and (not count or math.isclose(price,total/count)),
                 'Пересчитайте расходы '+role+' с учётом отклонённых попыток и единиц времени')
        if not actual or not count:need(price is None,'Без наблюдений или принятого результата цена неизвестна')
    need(measured['comparable'] is complete and bool(measured['reasons'])!=complete,'Укажите ограничение сравнения по попыткам М16')
    c.save('experiment.json',dict(observed=x,rates=rates,calculated=measured))
    return measured

def costs(c):
    rows=c.get(1,'baseline.json')['events'];hyp=c.get(7,'hypothesis.json')
    team=c.get(16,'team.json')
    rates=read(c.project/'delivery/rates.json')
    measured=compare_work(c,team,rates)
    version=c.get(17,'revision.json')
    c.run('git','merge-base','--is-ancestor',version['commit'],'HEAD')
    need(version['program']==sha((c.project/'m17.py').read_text()),'Повторите М17 на используемом обработчике')
    need(hyp['events']==rows and c.get(21,'feedback.json')['source']==c.get(20,'A.json')['release'],'М01, М07 и наблюдения A должны использовать свои исходные данные')
    flow=c.api(7,dict(events=rows,threshold=hyp['threshold'],until=max(r['at'] for r in rows)+3601))
    need(all(math.isclose(flow[k],hyp[k]) for k in ('baseline','pilot')),'Проверьте знаменатель и окно М07')
    data=[dict(work=2,review=3,wait=1,repair=1,rate=4,model=0,accepted=1),dict(work=1,review=1,wait=1,repair=1,rate=2,model=1,accepted=0)]
    sample={'manual':data,'one':[dict(data[0],model=3)],'two':[dict(data[0],model=7)]}
    payload=dict(baseline=flow['baseline'],pilot=flow['pilot'],threshold=hyp['threshold'],violations=0,costs=sample)
    result=c.api(22,payload)
    need(result['per_accepted']==dict(manual=37,one=31,two=35) and result['comparable'],'Затраты отклонённых попыток также входят в числитель')
    need(result['continue_pilot']==(flow['decision']=='pilot') and math.isclose(result['gain'],flow['pilot']-flow['baseline']),'Сопоставьте эффект с порогом М07')
    incomplete=c.api(22,dict(payload,pilot=None))
    need(incomplete['gain'] is None and not incomplete['continue_pilot'],'При неполном окне неизвестен прирост. Остановите сравнение.')
    probe=c.api(22,dict(payload,violations=1,costs=dict(sample,manual=[])))
    need(not probe['continue_pilot'] and not probe['comparable'] and probe['per_accepted']['manual'] is None,'При потере ручной базы условная экономия не подтверждена')
    before=queue(c.project/'var/ci.db')
    paths=set()
    observations={}
    for mode in ('baseline','pilot'):
        histories=[]
        for _ in range(2):
            dest='var/runs/'+uuid4().hex
            actual=c.api(22,dict(op='replay',flow='measure/flow.json',dest=dest,timeline=flow['timeline'][mode],until=max(r['at'] for r in rows)+3600))
            db=c.project/dest/'ci.db'
            need(db.is_file() and read(db.parent/'flow.json')==rows and db.resolve() not in paths,'Для каждого прогона нужен новый опыт М01 и исходный поток')
            paths.add(db.resolve())
            expected={x['id']:'cancelled' if 'cancelled' in x else 'done' for x in flow['timeline'][mode]}
            need(dict(dbrows(db,'select id,state from runs'))==expected,'Состояния новой очереди расходятся с расписанием')
            effects=sorted(dbrows(db,'select id,kind from effects'))
            need(effects==sorted((i,'start' if st=='done' else 'notify') for i,st in expected.items()),'Произошёл лишний старт или потеряно уведомление')
            receipts=dbrows(db,'select id,ref from receipts where code=200')
            need(len(receipts)==len({v for _,v in receipts})==sum(st=='cancelled' for st in expected.values()) and all(v for _,v in receipts),'Проверьте квитанции всех отмен')
            need(actual['window']==actual['units']==len({(r['branch'],r['change']) for r in rows}),'Считайте пары ветки и изменения с полным окном')
            need(math.isclose(actual['percent'],flow[mode]) and actual['violations']==0,'Сравните по последней ревизии изменения и целому окну М07')
            histories.append(dict(percent=actual['percent'],window=actual['window'],effects=effects,receipts=len(receipts)))
        need(histories[0]==histories[1],'Повтор не воспроизвёл первый опыт')
        observations[mode]=histories
    with isolated(c) as scratch:
        short=c.api(22,dict(op='replay',flow='measure/flow.json',dest='var/runs/short',timeline=flow['timeline']['pilot'],until=3599),cwd=scratch)
        need(short['percent'] is None and short['window']<short['units'],'При неполном окне сообщите о недостатке данных')
        illegal=[dict(id=r['id'],cancelled=0) if r['id']==rows[0]['id'] else r for r in flow['timeline']['pilot']]
        wrong=c.api(22,dict(op='replay',flow='measure/flow.json',dest='var/runs/wrong',timeline=illegal,until=8000),cwd=scratch)
        need(wrong['violations'] and not dbrows(scratch/'var/runs/wrong/ci.db',"select id from runs where id=? and state='cancelled'",rows[0]['id']),
             'При подмене расписания проверьте кандидата М07 до отмены')
    need(before==queue(c.project/'var/ci.db'),'М22 изменила рабочую очередь')
    extra=c.api(22,dict(payload,costs=dict(sample,one=sample['one']+[dict(work=0,review=0,wait=0,repair=0,rate=0,model=2,accepted=0)])))
    need(extra['per_accepted']['one']==33,'Повтор стоимостью 2 должен увеличить стоимость одной принятой работы на 2')
    proposal=read(c.project/'delivery/change.json')
    need(proposal['type'] in ('pause','own') and all(str(proposal[k]).strip() for k in ('purpose','invariant','rollback','policy','test','release','day30','day60','day90')),'Укажите цель C, прежнее свойство, критерий остановки, ответственных и три вехи')
    c.save('proposal.json',proposal)
    gate=c.get(19,'gate.json')
    own=c.get(19,'review.json')
    need(gate['eval']==sha(own) and gate['new']==own['new'],'Стоимость ревью берите из отчёта, включённого в выпуск')
    repeats=c.get(21,'revision21.json')['evaluation']
    need(own['batch']!=repeats['batch'] and repeats['worker'] and own['unit']==repeats['unit'],'Для повторного ревью нужна новая измеренная серия М21')
    series=[own,repeats]
    review_cost=sum(a[k]['cost'] for a in series for k in ('old','new'))
    boundary=c.api(22,dict(op='boundary',first=dict(net=9,reviews=2,accepted=1),second=dict(net=32,reviews=0,accepted=2)))
    equal=c.api(22,dict(op='boundary',first=dict(net=9,reviews=1,accepted=1),second=dict(net=32,reviews=2,accepted=2)))
    need(boundary['price']==3.5 and equal['price'] is None,'Для сравнения делите и расходы, и число повторов на количество принятых правок')
    release=c.get(20,'A.json')
    need(evidence(c.project,'A')['eval']==gate['eval'] and read(c.project/'var/releases/A/rollout.json')==release,
         'Сверьте фактически поставленный вариант A с журналом М20')
    review_price=review_cost*rates['token'] if c.live and own['unit']=='tokens' else None
    deployed=dict(chosen=team['experiment']['chosen'],release=release['release'],eval=gate['eval'],second_eval=sha(repeats),
                  unit=own['unit'],review_attempts=sum(len(v['sample']) for v in series),both_profiles_total=review_cost,
                  review_estimate=review_price,pilot_ms=release['pilot_ms'],recovery_ms=release['recovery_ms'],
                  pilot_estimate=release['pilot_ms']*rates['pilot_s']/1000,recovery_estimate=release['recovery_ms']*rates['pilot_s']/1000)
    measured.update(slots=team['slots'],team={k:team[k] for k in ('sequential_ms','parallel_ms')})
    gain=observations['pilot'][0]['percent']-observations['baseline'][0]['percent']
    report=dict(measured=measured,product=dict(gain=gain,threshold=hyp['threshold'],continue_pilot=flow['decision']=='pilot'),
                delivered=deployed,tariffs=rates,simulated=result,operations=sum(len(v[0]['effects']) for v in observations.values())*2,observations=observations)
    c.save('flow.json',report)
    return report,{'economics':'manual' if measured['comparable'] else 'missing','queue':'local'}

def prove_change(c,base):
    # Independent verifier supplies a fresh nonce and tests version B, C and a deliberately broken copy.
    nonce=uuid4().hex[:12]
    with tempfile.TemporaryDirectory(dir=c.project/'var') as work:
        old=Path(work)/'base.py';old.write_text(c.run('git','show',base+':m23.py'))
        result=[]
        for path in [old,c.project/'m23.py',c.project/'delivery/mutant.py']:
            reply=json.loads(c.run(sys.executable,'-B','delivery/change_test.py',input=json.dumps(dict(target=str(path),nonce=nonce)),timeout=60))
            need(reply['nonce']==nonce and reply['observation'],'Тест обязан вернуть наблюдение и идентификатор нового опыта')
            result.append(reply)
    need([r['passed'] for r in result]==[False,True,False] and all(result[1]['observation']!=r['observation'] for r in [result[0],result[2]]),'Ожидается содержательный отказ до правки, успех после неё и обнаружение мутации')
    return result

def pause(c):
    version=c.get(17,'revision.json')['commit']
    with isolated(c,version) as previous, copy_db(c,previous/'var') as (db,(a,b,d,f,x),branch):
        def act(op,value):
            return c.api(23,dict(op=op,db=str(db.relative_to(c.project)),value=value))
        need(act('read',a)['state']=='queued','Получите первоначальный снимок очереди')
        order=[('claim',d),('pause',branch),('pause',branch),('claim',a),('claim',b),('claim',d)]
        first=[act(*o)['changed'] for o in order]
        need(first==[1,1,0,0,1,0],'Зафиксированный захват сохраняется. Простого чтения до паузы недостаточно. Соседняя ветка доступна.')
        need(act('read',a)['state']=='queued' and act('read',d)['state']=='running','При паузе не удаляйте очередь и не останавливайте исполнителя')
        retry=c.api(17,dict(db=str(db.relative_to(previous)),commands=[['claim',a],['finish',d]]),cwd=previous)
        need(retry['replies']==[0,1] and not dbrows(db,"select id from effects where id=? and kind='start'",a),
             'Проверьте клиент из коммита М17. Пауза запрещает новый старт и разрешает завершение текущего.')
        need(act('read',a)['state']=='queued' and act('read',d)['state']=='done','После перезапуска потеряны очередь или завершение')
        second=[act(*o)['changed'] for o in [('resume',branch),('resume',branch),('claim',a),('claim',a)]]
        need(second==[1,0,1,0],'После возобновления нужен единственный захват')
        log=dbrows(db,'select seq,branch,id,op from branch_log where branch in (?,?) order by seq',branch,branch+'-b')
        observed=[(br,item,op) for _,br,item,op in log]
        need(observed==[(branch,d,'claim'),(branch,'','pause'),(branch+'-b',b,'claim'),(branch,'','resume'),(branch,a,'claim')] and len({row[0] for row in log})==len(log),'Сверьте порядок фиксации обоих захватов и паузы')
        need(set(dbrows(db,'select id,state from runs where id in (?,?,?)',a,b,d))=={(a,'running'),(b,'running'),(d,'done')},'Журнал и состояние работающих заданий разошлись')
        return log

def restored(c):
    old=c.get(12,'memory.json')
    status=json.loads(c.run(sys.executable,'-B','ops.py','status'))
    need(status['running'] and status['runs']==len(queue(c.project/'var/ci.db')),'Поднимите восстановленный проект через dev.py up')
    bank=memory(c,'M09')
    need(bank['project']!=old['project'] and bank['version']==old['adr'] and memory(c,'M01')['project']==bank['project'],
         'Остановите исходную установку. Используйте отдельный банк восстановленного проекта и проверьте версии источников.')
    need(not c.api(12,dict(op='recall',project=old['project'],id='M09'))['ok'],'Прежний банк недоступен новой установке')
    need(c.api(16,dict(op='recover'))['status']=='reused','В восстановленной копии проверьте граф и интеграцию М16')
    token='fresh'+uuid4().hex[:12]
    with isolated(c) as scratch:
        # No lab, state, old index or grading receipts. Both reads go through the public entry points.
        need(c.api(1,dict(op='put',id=token,branch='check',revision=token,t=2100),cwd=scratch)['changed']==1,'Не удалось подготовить новую сборку')
        def check_state(expected):
            result=c.api(6,dict(tool='ci.get_build',args=dict(id=token)),cwd=scratch)
            need(result.get('state')==expected and result.get('id')==token and 'ci.get_build' in result['tools']
                 and result['http']==[dict(id=result['call'],status=200)],'Нужен новый обмен MCP и HTTP в восстановленной среде')
            return result
        queued=check_state('queued')
        need(c.api(1,dict(op='claim',id=token,t=2101),cwd=scratch)['changed']==1,'Подготовьте контрольное изменение состояния')
        running=check_state('running')
        need(queued['call']!=running['call'] and running['state_version']>queued['state_version'],'При новой попытке требуется свежий вызов и изменённая версия')
        job=c.api(11,dict(id=token,skill='inspect-build',question='Проверьте состояние '+token),cwd=scratch)
        need(job['stop']=='finish' and job['state']=='running' and job['trace'][0]['id']==token and
             job['trace'][0]['call'] not in (queued['call'],running['call']) and not job['can_propose'] and
             job['mode']==('live' if c.live else 'rules'),'Восстановленный агент должен увидеть свежее состояние без права отмены')
    proof=dict(bank=bank['project'],adr=bank['version'],source=token,queued=queued,running=running,attempt=job['attempt'],call=job['trace'][0]['call'])
    c.save('restored.json',proof)
    return proof

def specification(c,kind,b):
    directory='specs/002-'+kind
    names=[directory+'/'+k+'.md' for k in ('spec','plan','tasks')]
    for name in names:
        need((c.project/name).is_file() and len((c.project/name).read_text().split())>=5,'Подготовьте артефакт новой задачи '+name)
    spec=names[0]
    change=c.run('git','log','--format=%H','--reverse',b+'..HEAD','--','m23.py').splitlines()
    need(change,'Реализуйте C после B, сохранив поведение контрольной версии')
    for name in names:
        need(c.run('git','show',change[0]+'^:'+name)==(c.project/name).read_text(),'Зафиксируйте требования и план до реализации C')
    version=fingerprint(c.project/spec)
    if kind=='pause':
        proof=contribution(c,'pause')
        need(proof['job']['contract']==version and proof['decision']['allow'],'Свяжите разрешение на правку с новой спецификацией C')
        need(c.run('git','show',proof['commit']+'^:'+spec)==(c.project/spec).read_text(),'Передайте агенту требование из коммита до правки')
        c.save('agent-C.json',proof)
    with isolated(c) as scratch:
        if c.live:
            command=['bash','.specify/scripts/bash/check-prerequisites.sh','--json','--require-spec','--require-tasks','--include-tasks']
            env=dict(os.environ,SPECIFY_FEATURE_DIRECTORY=directory,SPECIFY_FEATURE_NO_PERSIST='1')
            details=json.loads(c.run(*command,cwd=scratch,env=env))
            need(Path(details['FEATURE_DIR']).name==Path(directory).name and 'tasks.md' in details['AVAILABLE_DOCS'],'Проверьте спецификацию C скриптом Spec Kit')
            f=scratch/names[-1]
            f.rename(f.with_suffix('.tmp'))
            c.run(*command,cwd=scratch,env=env,ok=False)
        nonce='change'+uuid4().hex[:12]
        file=scratch/spec
        for step in (0,1):
            query=nonce+' iteration '+str(step)
            with file.open('a') as f:f.write('\n'+query+'\n')
            q=c.api(5,dict(query=query,vectors=c.live,scope='project'),cwd=scratch)
            need(any(row['path']==spec and row['version']==fingerprint(file) and query in row['text'] for row in q['hits'])
                 and (not c.live or q['mode']=='live'),'Обновите индекс М05 для свежей редакции спецификации C')
    c.save('specification.json',dict(spec=spec,version=version))
    return version

def final(c):
    spec=c.get(22,'proposal.json')
    need(read(c.project/'delivery/change.json')==spec,'Изменилось исходное задание C')
    proof=restored(c)
    guards=replay_guard(c)
    b=evidence(c.project,'B')
    need(b['live']==c.live and b['commit']!=head(c),'Сохраните B в предшествующем коммите с тем же профилем')
    c.run('git','merge-base','--is-ancestor',b['commit'],'HEAD')
    need(c.run('git','rev-parse',b['commit']+'^{tree}').strip()==b['tree'],'Подмена дерева B')
    history=validate(c.project,'B',b)
    need(history['after']==read(c.project/'var/releases/active.json'),'Зафиксируйте фактическое состояние после отката B')
    for client,allowed in [(dict(build='b7',key=uuid4().hex),True),(dict(build='b7'),False)]:
        need(c.api(23,dict(op='profile',client=client))['apply'] is allowed,'Перед применением нужен полный профиль клиента')
    need(c.run('git','show',b['commit']+':delivery/change_test.py')==(c.project/'delivery/change_test.py').read_text(),
         'Зафиксируйте независимый тест до реализации C и сохраните его без изменений')
    specification(c,spec['type'],b['commit'])
    before=prove_change(c,b['commit'])
    if spec['type']=='pause':
        extension=pause(c)
        with isolated(c) as scratch:
            (scratch/'pause_guard.py').write_text('def allowed(state,paused):return False\n')
            with sqlite3.connect(scratch/'var/ci.db') as src,sqlite3.connect(scratch/'var/probe.db') as dst:src.backup(dst)
            need(c.api(23,dict(op='claim',db='var/probe.db',value='run-42'),cwd=scratch)['changed']==0,
                 'Проверьте использование решения агента при захвате задания')
    else:extension='Дополните самопроверкой полноты требований'
    need(c.api(23,dict(op='check'))['ok'] is True,'Пройдите собственный тест C')
    # replay_guard already runs review-worker with role=review. Read build status with the inspection skill.
    skill=agent(c,'inspect-build')
    prior=memory(c,'M23')
    need(prior['project']==proof['bank'] and prior['source']=='delivery/C.md' and prior['version']==fingerprint(c.project/'delivery/C.md'),
         'Запишите вывод по C с текущим отпечатком delivery/C.md в восстановленный банк')
    reports=[read(c.project/'var/releases'/k/'evals.json') for k in ('A','B','C')]+[c.get(21,'revision21.json')['evaluation']]
    seen=set()
    for r in reports:
        ids={item['attempt'] for item in r['sample']}
        need(r['complete'] and len(ids)==len(r['sample'])==2*len(r['rows']) and not seen.intersection(ids),'При смене выпуска прежние ответы Evals недействительны')
        seen.update(ids)
    need(len({r['batch'] for r in reports})==4,'Получите отдельные серии Evals в М19, М21, B и C')
    x=flight(c.project,c.api,'C',c.live)
    need(x['release']!=b['release'] and x['attempt']!=b['attempt'],'Для C нужны свои проверки и отдельное решение')
    feedback=memory(c,'M23-feedback')
    need(feedback['version']==x['attempt'] and feedback['source']=='var/releases/C/rollout.json' and feedback['project']==proof['bank'],
         'Привяжите вывод по выпуску к текущей попытке C')
    next_id=uuid4().hex
    applied=c.api(23,dict(op='followup',attempt=next_id))
    need(applied['ok'] and applied['attempt']==next_id and applied['source']==x['attempt'] and applied['observation'],
         'В новом процессе получите знание по C и примените проверку на свежем входе')
    with isolated(c) as scratch:
        (scratch/'var/releases/C').mkdir(parents=True)
        shutil.copyfile(c.project/'var/releases/C/rollout.json',scratch/'var/releases/C/rollout.json')
        response=c.api(23,dict(op='followup',attempt=uuid4().hex,live=False),cwd=scratch)
        need(response['ok'] is False,'Отсутствующее знание не даёт подтверждения повтора')
    c.save('followup.json',applied)
    c.save('B.json',history);c.save('C.json',x)
    c.save('challenge.json',dict(before_after_mutation=before,extension=extension,guard=guards,skill=skill))
    summary=dict(type=spec['type'],B=history['reason'],review_ms=history['review_ms'],C=x['reason'],followup=applied['attempt'],prior=b['commit'],deployed=x['after'],observed=[r['passed'] for r in before])
    return summary,{'OTLP':'live' if c.live else 'local','Hindsight':'live' if c.live else 'alternative','MCP':'live','BGE':'live' if c.live else 'alternative','Spec Kit':'live' if c.live else 'manual','acceptance':'local' if spec['type']=='pause' else 'manual',**services(c)}
def verify(n,ctx):
    funcs={17:change,18:product,19:evals,20:release,21:incident,22:costs,23:final}
    try:
        values,components=funcs[n](ctx)
        return dict(observed=values,components=components)
    except (KeyError,IndexError,TypeError,sqlite3.Error) as e:
        raise ValueError(f'М{n}. Сверьте обязательные поля и таблицы с разделом README. {e}') from e

