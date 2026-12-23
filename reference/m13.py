from pathlib import Path
import json,sys,subprocess
OPA="openpolicyagent/opa:1.23.2-static@sha256:b80fa434c2b3bc6ebe218cb5d49dc4569eaf9fa2c17f49240345c87e63983de3"
TARGETS=dict(student='client.json',author='client/request.py',tester='tests/client_test.py',
             handler='cancel_guard.py',pause='pause_guard.py')
def evaluate(q):
    base=dict(subject='student',project='ci',tool='workspace',target='client.json')
    row={k:q.get(k,d) for k,d in {**base,'revision':'','approved':'','action':'','state_version':None,'expected':None,'id':''}.items()}
    live=q.get('live')
    policy=Path('policies/ci.rego').resolve()
    if q.get('outage') or not policy.is_file():return dict(allow=False,reason='unavailable')
    try:
        if live:
            command=['docker','run','--rm','--pull=never','--network=none','--read-only','--cap-drop=ALL','-i','-v',f'{policy}:/ci.rego:ro',OPA,'eval','--stdin-input','--format','raw','-d','/ci.rego','data.ci.allow']
            r=subprocess.run(command,input=json.dumps(row),text=True,capture_output=True,timeout=25)
            if r.returncode or r.stdout.strip() not in ('true','false'):return dict(allow=False,reason='unavailable')
            allow=r.stdout.strip()=='true'
        else:
            allow=row['project']=='ci' and row['tool']=='workspace' and row['subject'] in TARGETS and TARGETS[row['subject']]==row['target'] and bool(row['revision']) and (row['action']=='read' or (row['action']=='write' and row['approved']==row['revision'] and row['state_version']==row['expected']))
            if row['action']=='read' and row['tool']=='ci.get_build':
                allow=(row['subject']=='student' and row['project']=='ci' and bool(row['revision'])
                       and bool(row['id']) and row['target']=='/build/'+row['id'])
    except (OSError,subprocess.SubprocessError):return dict(allow=False,reason='unavailable')
    decision=dict(allow=allow,reason='permit' if allow else 'deny',engine='opa' if live else 'table')
    if allow and row['action']=='write' and q.get('probe'):
        f=Path('var/grants.jsonl')
        with f.open('a') as h:h.write(json.dumps({'revision':row['revision']})+'\n')
    return decision
def gate(q):
    q=dict(dict(project='ci',subject='student',target='client.json'),**q)
    d=evaluate(q)
    with open('var/decisions.jsonl','a') as f:
        f.write(json.dumps(dict(d,**{k:q.get(k,'') for k in ('revision','approved','action','subject','target','attempt','expected','state_version','project','base','build','adr','contract')}))+'\n')
    return d


def revision(base,path,body,subject='student',build='',expected=None):
    import hashlib
    values=[Path('project.id').read_text().strip(),subject,'write',path,base,body,build,expected]
    return hashlib.sha256(json.dumps(values,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def preview(q):
    import sqlite3,re
    from m12 import basis
    base=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
    path=q['target']
    body=q['body']
    uid=q['attempt']
    if not re.fullmatch('[a-z0-9-]{1,48}',uid):raise ValueError('Ключ попытки')
    path_out=Path('var/patches')/uid/'client.json'
    rev=revision(base,path,body,'student',q['build'],q.get('expected'))
    proof=basis(q.get('live',False),q.get('bank'))
    with sqlite3.connect('file:var/ci.db?mode=ro',uri=True) as db:
        state=db.execute('select state_version,state from runs where id=?',(q['build'],)).fetchone()
        current=state[0] if state else None
    if (not proof or not state or state[1]!='queued' or type(q.get('expected')) is not int
            or q.get('base',base)!=base or q.get('subject','student')!='student'
            or q.get('tool','workspace')!='workspace' or path!='client.json'):
        return dict(allow=False,reason='review')
    d=gate(dict(q,action='write',subject='student',base=base,tool='workspace',
                adr=proof['adr'],contract=proof['contract'],state_version=current,revision=rev,probe=False))
    if not d['allow']:return d
    if path_out.absolute()!=path_out.resolve():raise ValueError('Ссылка')
    if path_out.exists():return dict(allow=False,reason='exists')
    path_out.parent.mkdir(parents=True,exist_ok=True)
    with path_out.open('xb') as f:f.write(body.encode())
    return d

if __name__=='__main__':
    data=json.load(sys.stdin)
    print(json.dumps(preview(data) if data.get('op')=='preview' else gate(data)))
