"""Independent flight recorder. Used by the student only in the local test environment."""
import subprocess,json,time,sys,contextlib,hashlib,tempfile,re,sqlite3,math
from pathlib import Path
COLLECTOR='otel/opentelemetry-collector-contrib@sha256:e39311df1f3d941923c00da79ac7ba6269124a870ee87e3c3ad24d60f8aee4d2'
CONFIG="""receivers:
  otlp:
    protocols:
      http:
        endpoint: 0.0.0.0:4318
exporters:
  debug:
    verbosity: detailed
service:
  pipelines:
    traces:
      receivers: [otlp]
      exporters: [debug]
"""
def sha(x):return hashlib.sha256(json.dumps(x,sort_keys=True).encode()).hexdigest()
def need(x,reason):
    if not x:raise ValueError(reason)
def read(p):
    need(p.is_file(),f'Нет {p.name}. Подготовьте выпуск и решение инженера.')
    return json.loads(p.read_text())
@contextlib.contextmanager
def collector(live):
    if not live:
        yield None,lambda x:None
        return
    def docker(*a):
        r=subprocess.run(['docker',*a],capture_output=True,timeout=60,text=True)
        need(not r.returncode,'Проверьте Docker и локальный образ Collector из README. '+r.stderr[-180:])
        return r.stdout.strip()
    with tempfile.TemporaryDirectory() as d:
        cfg=Path(d)/'otel.yaml';cfg.write_text(CONFIG);cfg.chmod(0o644)
        cid=docker('run','--pull=never','-d','--read-only','--cap-drop=ALL','--memory=300m',
                   '-v',str(cfg)+':/etc/course.yaml:ro','-p','127.0.0.1::4318',COLLECTOR,'--config=/etc/course.yaml')
        need(re.fullmatch('[a-f0-9]{64}',cid),'Не получен ID Collector')
        try:
            port=int(docker('port',cid,'4318/tcp').rpartition(':')[2])
            def logs():
                r=subprocess.run(['docker','logs',cid],capture_output=True,text=True,timeout=10)
                return r.stdout+r.stderr
            for _ in range(60):
                if 'ready' in logs().lower():break
                time.sleep(.15)
            def seen(ids):
                for _ in range(35):
                    log=logs()
                    if all(x in log for x in ids):return
                    time.sleep(.2)
                raise ValueError('Collector не подтвердил traceId и оба spanId. Проверьте отправку полного пакета.')
            yield port,seen
        finally:docker('rm','-f',cid)
def evidence(project,name):
    folder=project/'var/releases'/name
    ticket=read(folder/'ticket.json')
    for s,k in [('tests','test'),('evals','eval')]:
        need(sha(read(folder/(s+'.json')))==ticket[k],'Не совпала версия '+s)
    need(sha({k:ticket[k] for k in ('commit','tree','name','live','test','eval')})==ticket['release'],'Состав выпуска изменился')
    need(ticket['name']==name and re.fullmatch('[0-9a-f]{32}',ticket['attempt']),'У каждой попытки нужен новый 32-значный traceId в hex')
    return ticket
def verify_trace(folder,ticket):
    traces=read(folder/'otlp.json')['resourceSpans']
    spans={}
    for resource in traces:
        service=next((x['value']['stringValue'] for x in resource['resource']['attributes'] if x['key']=='service.name'),'')
        for group in resource['scopeSpans']:
            for span in group['spans']:
                if span['traceId']!=ticket['attempt']:continue
                sid=span['spanId']
                need(service and re.fullmatch('[a-f0-9]{16}',sid) and int(sid,16) and sid not in spans,'Проверьте service.name и неповторяющиеся spanId.')
                need(int(span['endTimeUnixNano'])>=int(span['startTimeUnixNano'])>0,'Неверный интервал операции')
                spans[sid]=(service,span.get('parentSpanId'),{x['key']:x['value'].get('stringValue') for x in span.get('attributes',[])})
    ids=set(spans)
    need(any(parent in ids and spans[parent][0]!=service for service,parent,_ in spans.values()),
         'Нужны два связанных участка одной трассы в разных службах.')
    fields={k:v for srv,parent,attrs in spans.values() for k,v in attrs.items()}
    ids_pid={attrs.get('process.pid') for _,_,attrs in spans.values()}
    need(len(ids_pid)>=2 and all(str(v).isdigit() for v in ids_pid),'Укажите process.pid разных процессов API и исполнителя.')
    edge=read(folder/'rollout.json')['bad']
    need(edge['pid']!=edge['api_pid'] and {str(edge['pid']),str(edge['api_pid'])}<=ids_pid,'Идентификаторы процессов в OTLP не соответствуют пилоту.')
    reason={'A':'started_after_cancel','B':'review_latency','C':'rehearsal'}[ticket['name']]
    need(fields.get('release.id')==ticket['release'] and fields.get('pilot.stop')==reason and fields.get('worker.actual')=='v1',
         'Нужны атрибуты release.id, worker.actual и pilot.stop из реального журнала.')
    need(fields.get('ci.run')==edge['run'] and fields.get('ci.cancel')=='200' and fields.get('ci.claim')==('denied' if edge['blocked'] else '0')
         and fields.get('ci.started')==str(edge['starts']),'В одном следе свяжите запуск, HTTP-ответ, захват и фактический старт.')
    return [ticket['attempt'],*sorted(ids)]
def validate(project,name,t):
    folder=project/'var/releases'/name
    x=read(folder/'rollout.json')
    need(x['deployed'] is True and x['release']==t['release'] and x['attempt']==t['attempt'],'Решение принято для другой попытки')
    need(x['good']['worker']=='v2' and x['bad']['worker']=='v1' and x['recovered']['worker']==x['after']['worker']=='v2','Проверьте фактический состав до подмены, при отказе и после возврата')
    need(all(math.isfinite(x[k]) and x[k]>0 for k in ('pilot_ms','recovery_ms')),'Измерьте отдельно длительность пилота и возврата.')
    stages=[x[k] for k in ('good','bad','recovered')]
    need(len({obs['run'] for obs in stages})==3,'Используйте разные запуски на каждом этапе пилота.')
    for obs in stages:
        need(re.fullmatch('[a-zA-Z0-9._-]{1,80}',obs['run']),'Укажите локальный идентификатор запуска')
        db=folder/(obs['run']+'.db')
        need(db.is_file() and db.resolve()==db,'Сохраните отдельный снимок пилота для независимого подсчёта стартов')
        with contextlib.closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as con:
            state=con.execute('select state from runs where id=?',(obs['run'],)).fetchall()
            starts=con.execute("select count(*) from effects where id=? and kind='start'",(obs['run'],)).fetchone()[0]
            need(state==[('cancelled',)] and starts==obs['starts'],'Данные получателя расходятся с отчётом пилота')
    if name!='A':
        need(read(folder/'tests.json').get('guard') is True and read(folder/'evals.json').get('worker') is True,'Повторите TEST и Evals для разных составов')
    if name=='C':need(read(folder/'tests.json')['change']['ok'] is True and x['change']['ok'] is True and
                      x['change']['attempt']==t['attempt'] and x['change']['observation'],'Состав C требует проверки нового поведения в пилоте')
    for stage in ['good','recovered']:
        obs=x[stage]
        need(not obs['blocked'] and obs['starts']==0 and ['claim',0] in obs['events'] and ['cancel',200] in obs['events'],'Исправный состав не прошёл контрольную гонку '+stage)
    a=name=='A'
    review=read(folder/'evals.json')
    need(review['complete'] and review['live']==t['live'] and review['new']['decision']=='accept' and review['sample'],'Отчёт ревью неполон')
    need(all(r['mode']==('live' if t['live'] else 'replay') for r in review['sample']),'Учебные ответы не подтверждают вызов модели')
    need(x['bad']['starts']==int(a) and x['bad']['blocked']==(not a),'Проверьте эффект при подмене v2 на v1')
    if a:need(['claim',0] in x['bad']['events'] and ['cancel',200] in x['bad']['events'],'Сначала подтвердите отмену, затем зафиксируйте отказ в захвате')
    if not a:need(not any(event[0]=='claim' for event in x['bad']['events']),'Позднее обнаружение подмены')
    need(x['reason']=={'A':'started_after_cancel','B':'review_latency','C':'rehearsal'}[name] and x['before']==x['after'] and x['after']['release']!=t['release'],'Не удалось доказать причину и результат возврата')
    if name=='B':need(x['pilot_ms']>=x['review_ms']>500,'Для B нужен отдельный сигнал деградации')
    verify_trace(folder,t)
    return x
def flight(project,api,name,live):
    folder=project/'var/releases'/name
    t=evidence(project,name)
    need(t['live']==live,'Проверьте одинаковый профиль при подготовке и допуске')
    for field,ref in [('commit','HEAD'),('tree','HEAD^{tree}')]:
        need(t[field]==subprocess.check_output(['git','rev-parse',ref],cwd=project,text=True).strip(),'Изменился Git. Повторите подготовку выпуска '+name)
    decision=read(folder/'approval.json')
    need(decision==dict(attempt=t['attempt'],release=t['release'],approve=True),'Допуск должен относиться к этой попытке и сборке. При отказе остановите пилот.')
    def call(auth,port=None):
        return api(20,dict(op='deploy',name=name,approval=auth,port=port))['deployed']
    old=folder/'rollout.json'
    def history():return old.read_bytes() if old.is_file() else None
    h=history()
    for args in [dict(attempt='0'*32),dict(release='f'*64),dict(approve=False)]:
        need(call({**decision,**args}) is False and h==history(),'Остановите выпуск при несовпадении одобрения с составом')
    with collector(live) as (port,seen):
        need(call(decision,port) is True,'Нет свежего допуска. Подготовьте новую попытку '+name+' и заново сверьте отчёты.')
        x=validate(project,name,t)
        seen(verify_trace(folder,t))
    h=history()
    need(call(decision) is False and h==history(),'Повтор использованного допуска должен быть запрещён')
    need(read(project/'var/releases/active.json')==x['after'],'Наблюдаемая активная версия расходится с отчётом')
    return x
if __name__=='__main__':
    def api(n,d):
        d['live']='--live' in sys.argv
        r=subprocess.run([sys.executable,'-B',f'm{n}.py'],input=json.dumps(d),text=True,capture_output=True,timeout=240)
        need(r.returncode==0,r.stderr[-250:])
        return json.loads(r.stdout)
    try:print(json.dumps(flight(Path.cwd(),api,'B','--live' in sys.argv),ensure_ascii=False,indent=2))
    except Exception as e:raise SystemExit(str(e))

