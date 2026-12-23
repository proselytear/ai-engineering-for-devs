import sys,json,sqlite3,tempfile,subprocess
from pause_guard import allowed
from pathlib import Path

def profile(x):return bool(x.get('build') and x.get('key'))
def work(d):
    db=Path(d['db']).resolve()
    if not db.is_relative_to(Path('var').resolve()) or not db.is_file() or db.samefile('var/ci.db'):raise ValueError('copy')
    with sqlite3.connect(db) as c:
        c.executescript("""
        create table if not exists holds(branch text primary key);
        create table if not exists branch_log(seq integer primary key, branch text,id text,op text);
        create trigger if not exists held before update of state on runs
        when old.state='queued' and new.state='running' and
        exists(select 1 from holds where branch=old.branch)
        begin select raise(ignore); end;
        create trigger if not exists accepted after update of state on runs
        when old.state='queued' and new.state='running'
        begin insert into branch_log(branch,id,op) values(new.branch,new.id,'claim'); end;
        """)
        c.execute('begin immediate')
        op=d['op'];value=d['value']
        if op not in ('claim','pause','resume','read'):raise ValueError('Операция')
        branch=value;item=''
        if op=='pause':
            changed=c.execute('insert or ignore into holds values(?)',(value,)).rowcount
        elif op=='resume':
            changed=c.execute('delete from holds where branch=?',(value,)).rowcount
        else:
            item=value
            branch=c.execute('select branch from runs where id=?',(item,)).fetchone()[0]
            if op=='read':
                return dict(state=c.execute('select state from runs where id=?',(item,)).fetchone()[0])
            state=c.execute('select state from runs where id=?',(item,)).fetchone()[0]
            is_paused=bool(c.execute('select 1 from holds where branch=?',(branch,)).fetchone())
            if not allowed(state,is_paused):return dict(changed=0)
            changed=c.execute("""update runs set state='running',state_version=state_version+1
              where id=? and state='queued'""",(value,)).rowcount
        if changed and op!='claim':
            c.execute('insert into branch_log(branch,id,op) values(?,?,?)',(branch,item,op))
        return dict(changed=changed)
def check():
    with tempfile.TemporaryDirectory(dir='var') as f:
        db=Path(f)/'test.db'
        with sqlite3.connect(db) as c:
            c.execute('create table runs(id text primary key,branch text, revision text,state text,state_version integer default 1)')
            c.execute("insert into runs(id,branch,revision,state) values('one','t','v','queued')")
        assert work(dict(db=db,op='read',value='one'))['state']=='queued'
        work(dict(db=db,op='pause',value='t'))
        assert not work(dict(db=db,op='claim',value='one'))['changed']
        work(dict(db=db,op='resume',value='t'))
        assert work(dict(db=db,op='claim',value='one'))['changed']
        return dict(ok=True)
def pilot(attempt):
    target=Path('m23.py').resolve()
    request=json.dumps(dict(target=str(target),nonce=attempt))
    evidence=json.loads(subprocess.check_output([sys.executable,'-B','delivery/change_test.py'],input=request,text=True,timeout=60))
    return dict(ok=evidence['passed'],attempt=evidence['nonce'],observation=evidence['observation'])

def followup(d):
    from m12 import handle
    last=handle(dict(op='recall',live=d['live'],id='M23-feedback'))
    outcome=json.loads(Path('var/releases/C/rollout.json').read_text())
    if not last.get('ok') or last['version']!=outcome['attempt'] or last['source']!='var/releases/C/rollout.json':
        return dict(ok=False)
    if outcome['release'] not in last['fact']:return dict(ok=False)
    return dict(pilot(d['attempt']),source=last['version'])

if __name__=='__main__':
    d=json.load(sys.stdin)
    if d['op']=='profile':output=dict(apply=profile(d['client']))
    elif d['op']=='check':output=check()
    elif d['op']=='pilot':output=pilot(d['attempt'])
    elif d['op']=='followup':output=followup(d)
    else:output=work(d)
    print(json.dumps(output))
