from app.queue import queue
from pathlib import Path
import json,sys,os,hashlib,subprocess
from m02 import ask
from read_loop import cycle,inspect_queue
from contextlib import closing
import sqlite3

def rows():
    with closing(sqlite3.connect("file:var/ci.db?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        return [dict(r) for r in db.execute("SELECT id,branch,change_id AS change,revision,state,state_version FROM runs ORDER BY rowid")]

def local(action,argument):
    if action=='list':return dict(ids=[r['id'] for r in rows() if r['revision']==argument])
    return next((r for r in rows() if r['id']==argument),dict(error='missing'))

def agent(q):
    stage=q.get('stage',3)
    if stage==3:return inspect_queue(q,local)
    if type(stage)!=int or not 4<=stage<=6:return dict(stop='denied')
    from importlib import import_module
    return import_module('m%02d'%stage).agent(q)


def files():
    sources={}
    for name in ['README.md','app/queue.py','m03.py']:
        p=Path(name)
        if p.resolve()!=Path.cwd()/name or not p.is_file():continue
        txt=p.read_text()
        sources[name]=dict(content=txt,version=hashlib.sha256(p.read_bytes()).hexdigest())
    return sources

def session(q):
    if q['op']=='agent':return agent(q)
    if q['op']=='list':
        rows=queue(dict(op='list'))['rows']
        return dict(rows=[r for r in rows if q.get('branch') in (None,r['branch'])])
    packet=dict(commit=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),sources=files(),question=q.get('question',''))
    if q['op']=='check':
        return dict(stale=packet!=q['packet'])
    if q['op']=='review':
        serialized=json.dumps(packet,ensure_ascii=False)
        prompt='Укажите место, где теряется условие выбора ветки.\n'+serialized if q.get('live') else json.loads(Path('measure/examples.json').read_text())[4]['prompt']
        marker=os.getenv('REVIEW_MARKER')
        if marker and (marker in serialized or marker in prompt):return dict(error='private_marker')
        return dict(packet=packet,model=ask(dict(prompt=prompt,live=q.get('live'))))
    return packet
if __name__=="__main__":print(json.dumps(session(json.load(sys.stdin))))
