"""Black-box test for an installed release, designed before writing the algorithm."""
import json,sys,sqlite3,subprocess,tempfile
from pathlib import Path
q=json.load(sys.stdin)
with tempfile.TemporaryDirectory(dir='var') as work:
    ident=q['nonce'];branch='f-'+ident
    p=Path(work)/'test.db'
    with sqlite3.connect(p) as c:
        c.execute('create table runs(id text primary key,branch text, revision text,state text,state_version integer default 1)')
        c.execute("insert into runs(id,branch,revision,state) values(?,?,'v','queued')",(ident,branch))
    def ask(op,value):
        run=subprocess.run([sys.executable,'-B',q['target']],input=json.dumps(dict(db=str(p),op=op,value=value)),text=True,capture_output=True,check=True)
        return json.loads(run.stdout)
    assert ask('read',ident)['state']=='queued'
    ask('pause',branch)
    result=ask('claim',ident)['changed']
    with sqlite3.connect(p) as c:
        state=c.execute('select state from runs where id=?',(ident,)).fetchone()[0]
    print(json.dumps(dict(nonce=ident,passed=result==0 and state=='queued',observation={'changed':result,'state':state})))
