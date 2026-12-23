import sys,json
from pathlib import Path
from app.queue import queue

def source(path):
    raw=Path(path).read_bytes()
    rows=json.loads(raw)
    if not isinstance(rows,list) or not rows:raise ValueError('Ожидался непустой список событий')
    accepted={}
    for e in rows:
        if any(not isinstance(e[k],str) or not e[k] for k in ('id','branch','change','revision')):raise ValueError('Заполните поля запуска')
        if any(type(e[k])!=int or e[k]<0 for k in ('at','work')):raise ValueError('Неверное время')
        if accepted.setdefault(e['id'],e)!=e:raise ValueError('Противоречивый повтор события')
    return raw,sorted(accepted.values(),key=lambda e:e['at'])

def replay(path,name):
    raw,events=source(path)
    var=Path('var').resolve()
    target=Path(name).resolve()
    if var!=Path.cwd()/'var' or var not in target.parents:sys.exit('Выберите новый каталог внутри var/')
    target.mkdir(parents=True,exist_ok=False)
    (target/'flow.json').write_bytes(raw)
    for row in events:
        queue(dict(row,op='put',t=row['at']),target/'ci.db')
    print(json.dumps(dict(runs=len(events),db=str(target/'ci.db'))))

def snapshot():
    raw,events=source('measure/flow.json')
    if Path('var/ci.db').exists():return
    for row in events:
        queue(dict(row,op='put',t=row['at']))
        if row['id']=='run-41':queue(dict(op='claim',id='run-41',t=0))
    Path('var/flow.json').write_bytes(raw)
    queue(dict(op="review",id="run-41",t=1000))

if __name__=='__main__':
    try:
        if len(sys.argv)==1:snapshot()
        elif len(sys.argv)==4 and sys.argv[1]=='replay':replay(*sys.argv[2:])
        else:sys.exit('setup_ci.py [replay FLOW NEW_DIR]')
    except FileExistsError:sys.exit('Каталог занят. Укажите новое имя.')
    except (OSError,ValueError,TypeError,KeyError) as e:sys.exit(str(e))
