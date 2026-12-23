"""Локальный протокол. До ручной попытки ответы агентов недоступны."""
import concurrent.futures as cf
import hashlib,json,secrets,sqlite3,subprocess as sp,sys,tempfile,time
from pathlib import Path
from contextlib import closing
from threading import Barrier
from .patches import valid

ROOT=Path('var/study')
FILES=['client/request.py','tests/client_test.py']
SOURCES=['specs/001-cancel-build/expected.json','specs/001-cancel-build/tasks.md',
         'architecture/ADR.md','infra/limits.json','harness/profiles/restored.json']
def read(p):return json.loads(Path(p).read_text())
def create(p,data):
    with p.open('x') as out:json.dump(data,out,ensure_ascii=False,indent=2)
def fingerprint(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def freeze(q,request):
    ROOT.mkdir(parents=True,exist_ok=True)
    file=ROOT/'packet.json'
    if any(Path(p).exists() for p in FILES):raise ValueError('Нужна база до создания решений')
    data={k:request[k] for k in ('base','contract','live','slots')}
    data.update(sources={k:hashlib.sha256(Path(k).read_bytes()).hexdigest() for k in SOURCES},
                model='qwen3.5:4b',budget=6,seconds=1800,controls=['new','lost','wrong'],
                order=['manual','single','serial']+(['parallel'] if request['slots']==2 else []))
    if file.exists():
        stored=read(file)
        if any(stored[k]!=v for k,v in data.items()) or fingerprint({k:v for k,v in stored.items() if k!='packet'})!=stored['packet']:
            raise ValueError('Изменились условия. Сохраните попытки и вернитесь к снимку М15.')
        return stored
    if q.get('op')!='freeze':raise ValueError('Сначала зафиксируйте входы через freeze')
    data.update(study=secrets.token_hex(12),frozen=time.time_ns())
    data.update(packet=fingerprint(data))
    create(file,data)
    return data

def attempt(packet,variant,mode):
    row={k:packet[k] for k in ('base','contract','model','budget','seconds','packet')}
    return dict(row,variant=variant,attempt=secrets.token_hex(12),mode=mode,started=time.time_ns(),
                timing='unmeasured',work=0,review=0,repair=0,wait=0,compute_ms=0,elapsed_ms=0,accepted=False,reason='')
def timing(row,values):
    if values:
        for k in ('work','wait','review','repair'):
            v=values[k]
            if type(v) not in (int,float) or not 0<=v<=row['seconds']:raise ValueError('Нужны секунды участия человека')
            row[k]=v
        row.update(timing='recorded')
def manual(q,packet):
    file=ROOT/'manual.json'
    if file.exists():raise ValueError('Ручной опыт уже завершён')
    row=attempt(packet,'manual','manual' if q.get('folder') else 'control')
    if row['mode']=='manual':
        path=Path(q['folder']).resolve()
        if path.is_relative_to(Path.cwd()) or sp.check_output(['git','rev-parse','HEAD'],cwd=path,text=True).strip()!=row['base']:
            raise ValueError('Отдельная копия должна начинаться с той же базы')
        row.update(files={k:(path/k).read_bytes().decode() for k in FILES},elapsed_ms=q['elapsed_ms'],
                   learning=q['learning'],isolated=secrets.token_hex(8))
        timing(row,q['timing'])
    else:
        if not q.get('reason','').strip():raise ValueError('Укажите причину отсутствия ручного опыта')
        row.update(reason=q['reason'],files={})
    row.update(finished=time.time_ns())
    create(file,row)
    return dict(attempt=row['attempt'],mode=row['mode'])

def run_trial(packet,variant,assignments,context):
    row=attempt(packet,variant,'live' if packet['live'] else 'replay')
    started=time.monotonic()
    slots=2 if variant=='parallel' else 1
    roles=['single'] if variant=='single' else ['author','tester']
    barrier=Barrier(2) if slots==2 else None
    def task(role):
        with tempfile.TemporaryDirectory() as d:
            project=Path(d)/'project'
            sp.run(['git','clone','-q','--no-local','--',str(Path.cwd()),str(project)],check=True)
            if sp.check_output(['git','rev-parse','HEAD'],cwd=project,text=True).strip()!=packet['base']:
                raise ValueError('В копии другая база')
            private=project/'var'
            private.mkdir()
            identity=secrets.token_hex(6)
            (private/'instance').write_text(identity)
            for db in ('ci.db','memory.db'):
                with closing(sqlite3.connect((Path.cwd()/'var'/db).as_uri()+'?mode=ro',uri=True)) as src:
                    with closing(sqlite3.connect(private/db)) as dst:src.backup(dst)
            task='client+test' if role=='single' else assignments[role]
            create(private/'assignment.json',dict(task=task,packet=packet['packet'],receiver=identity))
            args=dict(context,op='trial',task=task,role=role,live=packet['live'],base=packet['base'],
                      max_calls=packet['budget']//len(roles))
            if not packet['live']:args['fixture']=read(ROOT/(role+'.json'))
            if barrier:barrier.wait(timeout=45)
            start=time.monotonic()
            result=json.loads(sp.check_output([sys.executable,'-B','m16.py'],cwd=project,text=True,
                                              input=json.dumps(args),timeout=packet['seconds']))
            finish=time.monotonic()
            result.update(start=start,finish=finish,queued=started,duration_ms=(finish-start)*1000,isolation=identity)
            return result,(private/'actions.jsonl').read_text()
    with cf.ThreadPoolExecutor(max_workers=slots) as ex:outputs=list(ex.map(task,roles))
    jobs=[j for j,log in outputs]
    # Перенос журнала только после завершения обеих независимых сессий.
    with open('var/actions.jsonl','a') as out:
        for j,log in outputs:out.write(log)
    files=dict(zip(FILES,[jobs[0]['body'],jobs[0]['test'] if variant=='single' else jobs[1]['body']]))
    row.update(files=files,jobs=jobs,finished=time.time_ns(),elapsed_ms=(time.monotonic()-started)*1000,
               compute_ms=sum(a['ms'] for j in jobs for a in j['model_attempts']) if packet['live'] else 0)
    if not all(j['ok'] for j in jobs):row['reason']='Исчерпан бюджет предложений'
    if row['elapsed_ms']>1000*row['seconds']:row['reason']='Истекло время'
    create(ROOT/(row['attempt']+'.json'),row)
    return row

def collect(packet,assignments,context,previous=()):
    rows=list(previous) or [read(ROOT/'manual.json')]
    if rows[0]['packet']!=packet['packet']:raise ValueError('Ручная работа выполнена в другой серии')
    for variant in (packet['order'][1:] if not previous else packet['order'][-1:]):
        rows.append(run_trial(packet,variant,assignments,context))
    return dict(packet,attempts=rows,chosen=packet['order'][-1])

def assess(study,times):
    for row in study['attempts']:
        if row['variant']!='manual':timing(row,times.get(row['attempt']))
        if row['reason']:continue
        if row['elapsed_ms']>1000*study['seconds']:row['reason']='Истекло время'
        elif not all(valid(role,row['files'][key]) for role,key in zip(('author','tester'),FILES)):
            row['reason']='Проверка двух файлов до исполнения не пройдена'
        row['accepted']=not row['reason']
    reasons=[]
    rows=study['attempts']
    if not study['live']:reasons.append('Использованы учебные ответы')
    if rows[0]['mode']=='control':reasons.append(rows[0]['reason'])
    if any(a['timing']!='recorded' for a in rows):reasons.append('Время участия человека измерено не полностью')
    if any(not any(a['accepted'] for a in rows if a['variant']==v) for v in study['order']):
        reasons.append('Не у всех вариантов есть принятые комплекты')
    if any(r.get('error') for a in rows for j in a.get('jobs',[]) for r in j['model_attempts']):
        reasons.append('Потерян ответ модели')
    study.update(comparable=not reasons,reasons=reasons)
    return rows[-1]['accepted']
