"""Observe the effects of an independently launched m17.py."""
import sys,json,sqlite3,tempfile,subprocess,hashlib
from pathlib import Path
def run(n,**payload):
    r=subprocess.run([sys.executable,'-B',f'm{n}.py'],input=json.dumps(payload),text=True,capture_output=True,timeout=160)
    if r.returncode:raise RuntimeError('m%s: '%n+r.stderr[-400:])
    return json.loads(r.stdout)
def judge(x):
    return [k for k in ('state','starts','notifications','code') if x[k]!=x['expected'][k]]
def mutate(kind):
    path='m17.py' if kind=='start' else 'app/cancel.py'
    source=Path(path).read_text()
    old,new={
        'start':("if op=='claim' and rows==1:","if op=='claim':"),
        'receipt':("return seen[1],seen[2]","return seen[1],seen[2]+'-new'")
    }[kind]
    if source.count(old)!=1:raise ValueError('Проверьте точку мутации')
    return dict(path=path,source=source.replace(old,new))
def self_test():
    with tempfile.TemporaryDirectory(dir='var') as work:
        db=Path(work)/'test.db'
        with sqlite3.connect('var/ci.db') as orig,sqlite3.connect(db) as c:
            orig.backup(c)
            for i in ('a','b','c','d'):c.execute("insert into runs(id,branch,revision,state) values(?,?,?,'queued')",('test-'+i,'t','v'))
        def call(*cmd):return run(17,db=str(db),commands=cmd)
        def observation(i,out):
            state=call(['read',i])['replies'][0]
            with sqlite3.connect(db) as c:
                a=dict(c.execute("select kind,count(*) from effects where id=? group by kind",(i,)))
            return [state,a.get('start',0),a.get('notify',0),out['http'][0]]
        assert call(['read','test-a'])['replies']==['queued']
        one=call(['cancel','test-a','key-a'])
        call(['claim','test-a'],['deliver','test-a'],['deliver','test-a'])
        call(['claim','test-b'])
        two=call(['cancel','test-b','key-b'])
        lost=call(['drop','test-c','key-c'])
        with sqlite3.connect(db) as c:
            before=c.execute('select ref from observed_drop where k=? and id=? and code=200',('key-c','test-c')).fetchone()[0]
            assert c.execute('select ref from receipts where k=? and id=? and code=200',('key-c','test-c')).fetchall()==[(before,)]
        three=call(['cancel','test-c','key-c'],['deliver','test-c'],['deliver','test-c'])
        with sqlite3.connect(db) as c:
            after=c.execute('select ref from receipts where k=? and id=? and code=200',('key-c','test-c')).fetchall()
        wrong=call(['cancel','test-d','key-c'],['read','test-d'])
        actual={k:observation(i,out) for k,i,out in [('C1','test-a',one),('C2','test-b',two),('C3','test-c',three)]}
        expected=json.loads(Path('tests/release/expected.json').read_text())
        proof=['new' if one['proofs'][0] else 'no','no' if two['proofs'][0] is None else 'new',
               'same' if three['proofs'][0]==before else 'new']
        seen={k:dict(state=row[0],starts=row[1],notices=row[2],status=row[3],proof=token)
              for (k,row),token in zip(actual.items(),proof)}
        matched=run('08',seen=seen)['passed']
        issues=[k for k in expected if actual[k]!=expected[k] or k not in matched]
        if not one['proofs'][0] or two['proofs'][0] is not None:issues.append('proof')
        if not (lost['http']==[None] and before and after==[(before,)] and three['proofs'][0]==before):issues.append('receipt')
        if wrong['replies']!=[409,'queued']:issues.append('binding')
        return dict(passed=not issues,issues=issues,cases=actual,same_receipt='receipt' not in issues,
                    build={name:hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in
                           ('m17.py','m07.py','app/cancel.py','client/request.py','cancel_guard.py','tests/release/expected.json')})
if __name__=='__main__':
    d=json.load(sys.stdin)
    print(json.dumps(self_test() if d['op']=='test' else mutate(d['kind']) if d['op']=='mutate' else dict(problems=judge(d))))
