from pathlib import Path
import json,sys,sqlite3
def profile(x):return bool(x.get('build') and x.get('key'))
def work(d):
    db=Path(d['db']).resolve()
    if not db.is_relative_to(Path('var').resolve()) or not db.is_file():raise ValueError('copy')
    if d['op'] in ('pause','resume'):return dict(changed=1)
    with sqlite3.connect(db) as c:
        if d['op']=='read':return dict(state=c.execute('select state from runs where id=?',(d['value'],)).fetchone()[0])
        return dict(changed=c.execute("update runs set state='running' where state='queued' and id=?",(d['value'],)).rowcount)
if __name__=='__main__':
    d=json.load(sys.stdin)
    print(json.dumps(dict(apply=profile(d['client'])) if d['op']=='profile' else work(d)))
