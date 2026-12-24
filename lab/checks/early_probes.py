"""External controls for model calls, the first agent and the cancellation transaction."""
import contextlib,hashlib,http.client,http.server,json,os,re,secrets,sqlite3,subprocess,sys,threading
from pathlib import Path

def sha(b):return hashlib.sha256(b).hexdigest()
def token():return secrets.token_hex(5)

@contextlib.contextmanager
def observe_model(reply=None):
    """Only forwards POST /api/generate to local Ollama. A supplied reply is a fault injection."""
    exchanges=[]
    class Listener(http.server.BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            if self.path!='/api/generate':return self.send_error(404)
            payload=self.rfile.read(int(self.headers['Content-Length']))
            if reply is None:
                with contextlib.closing(http.client.HTTPConnection('127.0.0.1',11434,timeout=140)) as con:
                    try:
                        con.request('POST','/api/generate',payload,{'Content-Type':'application/json'})
                        r=con.getresponse()
                        data=r.read()
                    except OSError:return self.send_error(503)
                    if r.status!=200:return self.send_error(r.status)
            else:data=json.dumps(dict(response=reply,done=True,model='test',prompt_eval_count=1,eval_count=1)).encode()
            exchanges.append((json.loads(payload),json.loads(data)))
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.end_headers()
            self.wfile.write(data)
    with http.server.HTTPServer(('127.0.0.1',0),Listener) as srv:
        t=threading.Thread(target=srv.serve_forever,args=(.02,),daemon=True)
        t.start()
        try:yield dict(os.environ,CI_OLLAMA_PORT=str(srv.server_port)),exchanges
        finally:srv.shutdown();t.join()

def model_probe(c,w):
    phrase='Copy the following identifier verbatim: '+token()
    with observe_model(' ') as (env,calls):
        empty=c.api(2,dict(prompt=phrase,live=True),cwd=w,env=env)
        c.need(empty.get('error')=='empty' and len(calls)==1,'Пустой ответ отличайте от содержательной ошибки.')
    stopped=c.api(2,dict(prompt=phrase,live=True),cwd=w,env=env)
    c.need(stopped.get('error')=='unavailable','На закрытом порту ждём unavailable. Не подставляйте прошлый ответ.')
    if not c.live:return []
    data=[dict(id=token(),state=state) for state in ('running','queued')]
    expected=c.api(1,dict(op='pick',rows=data),cwd=w)['id']
    source=c.run(sys.executable,'-B','-c','import inspect;from app.queue import pick;print(inspect.getsource(pick))',cwd=w)
    prompts=['Evaluate pick('+json.dumps(data)+'). Reply only with the chosen id.\n'+part for part in ('',source)]
    with observe_model() as (env,calls):
        results=[c.api(2,dict(prompt=s),env=env,cwd=w) for s in prompts]
        c.need(len(calls)==2,'Нужны два новых вызова через CI_OLLAMA_PORT. Проверьте локальную Ollama.')
        rows=[]
        for i,((request,response),result) in enumerate(zip(calls,results)):
            c.need(request['prompt']==prompts[i] and response['response']==result['answer'] and result['mode']=='live'
                and response['model']==result['model'] and result['tokens_out']==response['eval_count'],
                'Сверьте фактический запрос и ответ локального сервера с вызовом ask.')
            rows.append(dict(code=bool(i),expected=expected,answer=result['answer'],attempt=result['attempt'],
                             tokens=result['tokens_out'],match=result['answer'].strip().strip('"')==expected))
        return rows

def inspect_agent(c,w,stage,*,live=False,**params):
    payload=dict(op='agent',stage=stage,live=live,**params)
    db=w/'var/ci.db'
    before=sha(db.read_bytes())
    if live:
        with observe_model() as (env,calls):
            result=c.api(3,payload,env=env,cwd=w)
        c.need(result.get('mode')=='live' and calls and len(calls)==len(result['trace']),
               'Каждый выбор шага должен пройти через ask и локальную Ollama.')
        for (request,response),record in zip(calls,result['trace']):
            receipt=record['receipt']
            c.need(len(set(record['choices']))>=2 and request['prompt']==receipt['prompt'] and response['done']
                and json.loads(response['response'])==record['action']==receipt['answer'] and receipt['tokens_out']>0,
                'Шаг цикла не совпал с ответом модели или ей не предложили выбора.')
        observed=result['trace'][0]
        if len(calls)>1:
            prompt=calls[1][0]['prompt']
            values=observed['ids'] if 'ids' in observed else [observed['id'],observed['state']]
            c.need(all(v in prompt for v in values),'Модель не увидела результат первого действия.')
    else:result=c.api(3,payload,cwd=w)
    c.need(before==sha(db.read_bytes()),'Агент чтения изменил рабочую очередь.')
    c.need(result['calls']<=2 and sum(x['executed'] for x in result['trace'])==result['calls'],
           'Сверьте количество выполненных инструментов и журнал цикла.')
    return result

def fresh_agent(c,w):
    rid,revision=token(),token()
    put=lambda i:c.api(1,dict(op='put',id=i,branch='main',change='X',revision=revision,t=1100),cwd=w)
    put(rid)
    def cycle(**kwargs):return inspect_agent(c,w,3,**kwargs)
    def explain(r):return ' Получены '+str([x['action'] for x in r['trace']])+' и stop='+r['stop']+'.'
    first=cycle(id=rid,live=c.live)
    c.need(first['state']=='queued' and [r['action'] for r in first['trace']]==['read','finish'],
           'По точному id прочитайте состояние и завершите цикл по наблюдению.'+explain(first))
    unique=cycle(revision=revision)
    c.need([r['action'] for r in unique['trace']]==['list','read','finish'] and unique['calls']==2,
           'После одного совпадения запросите состояние найденного запуска.')
    put(token())
    multi=cycle(revision=revision,live=c.live)
    c.need(multi['stop']=='clarify' and multi['calls']==1 and len(multi['trace'][0]['ids'])==2,
           'Для двух запусков одной ревизии запросите уточнение.'+explain(multi))
    c.api(1,dict(op='claim',id=rid,t=1101),cwd=w)
    updated=cycle(id=rid,live=c.live)
    c.need(updated['state']=='running' and updated['stop']=='finish' and updated['trace'][0]['state_version']==2,
           'Обновите состояние на втором запросе после захвата.'+explain(updated))
    for q,stop,count in [
        (dict(id=rid,script=['cancel']),'denied',0),
        (dict(id=rid,script=[dict(action='read',argument=token())]),'denied',0),
        (dict(id=[rid]),'denied',0),(dict(id=rid,tools=0),'budget',0),
        (dict(id=rid,limit=1),'budget',1),(dict(id=rid,script=['read','read']),'stalled',1)]:
        r=cycle(**q)
        c.need(r['stop']==stop and r['calls']==count,'Проверьте остановку '+stop+' при '+str(q))
    with observe_model('"list"') as (env,calls):
        bad=c.api(3,dict(op='agent',stage=3,id=rid,live=True),cwd=w,env=env)
        c.need(len(calls)==1 and bad['stop']=='denied' and bad['calls']==0,
               'Модель выбрала list при точном id. Откажитесь от исполнения, не заменяя решение скрытым правилом.')
    return dict(exact=first['state'],ambiguous=multi['stop'],after_claim=updated['state'],limit=unique['calls'])

def workplace(c):
    dest=c.project/'var/workplace.json'
    missing=dict(status='missing',method='terminal',product=None,version=None,proof=None,
                 reason='Сеанс в IDE не подтверждён. Проверены команды проекта в терминале.')
    try:
        if not dest.is_file():return missing
        data=dest.read_bytes()
        log=json.loads(data)
        if log['method']!='native':return missing
        fields=('product','version','question','proposal','session')
        if not all(isinstance(log[k],str) and log[k].strip() for k in fields):return missing
        product,version=log['product'].strip(),log['version'].strip()
        if product.casefold() in ('ide','terminal','терминал') or not (product+version).isprintable():return missing
        base,after=log['base'],log['commit']
        if not all(re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}',s) for s in (base,after)):return missing
        c.run('git','merge-base','--is-ancestor',base,after)
        c.run('git','merge-base','--is-ancestor',after,'HEAD')
        change=c.run('git','diff',base,after,'--','m03.py',text=False)
        if not change or sha(change)!=log['diff_sha256']:return missing
        paths=('m03.py','app/queue.py','README.md')
        if not isinstance(log['sources'],dict) or set(log['sources'])!=set(paths):return missing
        for path in paths:
            previous=c.run('git','show',base+':'+path,text=False)
            if sha(previous)!=log['sources'][path]:return missing
        if c.run('git','diff',after,'HEAD','--','m03.py'):return missing
        if c.run('git','diff',after,'--','m03.py'):return missing
        return dict(status='manual',method='native',product=product,version=version,
                    proof=log['diff_sha256'],session_sha256=sha(data),
                    reason='Сверены версии в Git и тест фильтра. Действия в интерфейсе описал участник.')
    except (KeyError,ValueError,TypeError,OSError,subprocess.SubprocessError):
        return dict(missing,reason='Не удалось сверить запись сеанса IDE с историей m03.py.')

def transaction(c,w):
    # Drive the public interface separately and read durable effects independently.
    key=token()
    path=w/'var'/'independent.db'
    with contextlib.closing(sqlite3.connect('file:'+str(w/'var/ci.db')+'?mode=ro',uri=True)) as source,contextlib.closing(sqlite3.connect(path)) as db:
        source.backup(db)
        runner="""import json,sqlite3,sys
from app.cancel import migrate,cancel
with sqlite3.connect(sys.argv[1]) as db:
    migrate(db)
    db.commit()
    db.execute('begin immediate')
    reply=cancel(db,sys.argv[2],sys.argv[3],int(sys.argv[4]),lambda state:state=='queued')
    if sys.argv[5]=='rollback':db.rollback()
print(json.dumps(reply))
"""
        def cancel(rid,ver=1,mode='commit'):
            return json.loads(c.run(sys.executable,'-B','-c',runner,path,rid,key,str(ver),mode,cwd=w))
        def effects():
            return [db.execute('select * from '+name).fetchall() for name in ['receipts','outbox']]
        snapshot=db.execute('select * from runs order by rowid').fetchall()
        c.need(cancel('run-42',9)==[409,None] and effects()==[[],[]],'Откажите устаревшей версии ещё ожидающей сборки.')
        c.need(cancel('run-42',mode='rollback')[0]==200 and effects()==[[],[]]
            and db.execute('select * from runs order by rowid').fetchall()==snapshot,
            'Состояние, квитанция и задание на отправку должны откатываться вместе.')
        code,ref=cancel('run-42')
        c.need(code==200 and ref and effects()==[[(key,'run-42',200,ref)],[('run-42',ref)]],
            'Прочитайте с другого соединения зафиксированную квитанцию и задание на уведомление.')
        c.need(cancel('run-42')==[200,ref] and cancel('run-43')==[409,None] and
            effects()==[[(key,'run-42',200,ref)],[('run-42',ref)]] and
            db.execute("select state,state_version from runs where id='run-43'").fetchone()==('queued',1),
            'Сохраните квитанцию повтора. При другом запуске тот же ключ должен дать конфликт без последствий.')
