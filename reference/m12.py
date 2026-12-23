from pathlib import Path
import sys,json,sqlite3,re,hashlib
import hindsight_io as svc
def take(r):
    data={k:str(r[k]) for k in ('id','fact','version','source')}
    if not re.fullmatch('[a-zA-Z0-9_-]{1,48}',data['id']) or not all(data.values()) or len(json.dumps(data,ensure_ascii=False))>3600:raise ValueError('Ожидался краткий вывод, источник, ключ и версия')
    if any(w in str(data).lower() for w in ['authorization:', 'password=', 'private key', 'token=']):raise ValueError('Удалите секреты')
    return data
DECISIONS={'M01':'measure/flow.json','M03':'m03.py','M07':'specs/hypothesis.json',
           'M08':'specs/001-cancel-build/spec.md','M09':'architecture/ADR.md','M11':'AGENTS.md'}
def current_source(row):
    name=DECISIONS.get(row['id'])
    if not name:return True
    p=Path(name)
    return (p.is_file() and p.resolve()==Path.cwd()/name and row['source']==name
            and hashlib.sha256(p.read_bytes()).hexdigest()==row['version'])
def basis(live=False,project=None):
    records=[]
    for key in ('M08','M09'):
        q=dict(op='recall',id=key,live=live)
        if project is not None:q['project']=project
        r=handle(q)
        if not r['ok']:return None
        records.append(r)
    return dict(contract=records[0]['version'],adr=records[1]['version'],fact=records[1]['fact'],
                retry=records[0]['fact'],bank=records[0]['project'])
def handle(q):
    op=q['op'];live=q.get('live',False)
    p,owner=svc.config()
    if q.get('project',owner)!=owner:return {'ok':False,'fact':None,'reason':'foreign'}
    if op=='reconcile':
        from harness.agent import api
        earlier=handle(dict(q,op='recall'))
        if not earlier['ok']:return dict(decision='investigate')
        row=api(6,dict(tool='ci.get_build',args=dict(id=q['build']),live=live,offline_ci=q.get('offline_ci',False)))
        if row.get('id')!=q['build'] or not row.get('state'):return dict(before=earlier['fact'],state=None,decision='investigate')
        return dict(decision='confirmed' if earlier['fact']==row['state'] else 'review',state=row['state'],before=earlier['fact'])
    if op=='stop':
        if live:svc.stop()
        return dict(ok=True)
    p.parent.mkdir(exist_ok=True)
    with sqlite3.connect(p) as db:
        db.execute('create table if not exists facts(id text,version text,body text,primary key(id,version))')
        db.execute('create table if not exists active(id text primary key,version text)')
        def save(row):
            data=take(row)
            i,v,b=data['id'],data['version'],svc.encoded(data)
            db.execute('insert or ignore into facts values(?,?,?)',(i,v,b))
            if db.execute('select body from facts where id=? and version=?',(i,v)).fetchone()[0]!=b: raise ValueError('Одна версия не может обозначать разные факты')
            db.execute('insert or replace into active values(?,?)',(i,v))
        if op=='import':
            for line in Path('var/knowledge.jsonl').read_text().splitlines():
                if not line.strip():continue
                event=json.loads(line)
                if event['id'] in DECISIONS:save(event)
        if op=='remember':save(q)
        current={i:json.loads(b) for i,b in db.execute('select id,body from facts join active using(id,version)')}
        if op=='recall' and q['id'] not in current:return dict(ok=False,fact=None,reason='missing')
        ids=[q['id']] if op in ('remember','recall') else list(current)
        if any(not current_source(current[i]) for i in ids):
            db.rollback()
            return dict(ok=False,fact=None,reason='stale')
        result=dict(ok=True,project=owner,versions=db.execute('select count(*) from facts').fetchone()[0],ids=sorted(current),backend='Hindsight' if live else 'SQLite')
        if not live and op=='recall':result.update(current[q['id']])
        if live:
            prefix=svc.start()
            if op in ['remember','import','restore']:
                batch={q['id']:current[q['id']]} if op=='remember' else current
                if batch:svc.send(prefix,batch)
                for k,v in batch.items():svc.remote_read(prefix,k,v)
            if op=='recall':result.update(svc.remote_read(prefix,q['id'],current[q['id']]))
        return result
if __name__=='__main__':print(json.dumps(handle(json.load(sys.stdin)),ensure_ascii=False))
