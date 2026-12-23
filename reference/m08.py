from pathlib import Path
import json,sys
def rules():
    base=Path('specs/001-cancel-build')
    def rows(name):
        return [[s.strip() for s in row.strip('|').split('|')] for row in (base/name).read_text().splitlines() if row.strip() and not row.startswith('#')]
    try:
        cases=rows('spec.md')
        plan=rows('plan.md')
        tasks=rows('tasks.md')
        spec={k:dict(status=int(code),state=state,starts=int(starts),notices=int(notices),proof=proof) for k,code,state,starts,notices,proof in cases}
        expected=json.loads((base/'expected.json').read_text())
        if expected!=spec:return dict(valid=False)
        if len(spec)!=3 or len(cases)!=len(plan) or len(tasks)!=len(plan):return dict(valid=False)
        for i in '123':
            k='C'+i
            if len([1 for code,t,state,msg in plan if (code,t,state)==(k,'V'+i,spec[k]['state']) and msg])!=1:return dict(valid=False)
            if len([1 for a,b,c,msg in tasks if (a,b,c)==('T'+i,k,'V'+i) and msg])!=1:return dict(valid=False)
        return dict(valid=True,cases=spec)
    except (ValueError,KeyError,OSError):return dict(valid=False)
def check(q):
    r=rules()
    if not r['valid']:return r
    return dict(r,passed=[k for k,v in r['cases'].items() if q.get('seen',{}).get(k)==v])
if __name__=="__main__":print(json.dumps(check(json.load(sys.stdin))))
