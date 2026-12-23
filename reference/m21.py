import json,sys,time
from pathlib import Path
from m18 import run
def guard(x):
    return bool(x.get('expected') and x.get('actual')==x['expected'])
def review(x):
    skill=Path('harness/skills/review-worker/SKILL.md').read_text()
    if not skill.strip():raise ValueError('Нет навыка')
    return 'accept' if guard(x) else 'block'
def reproduce():
    import uuid
    from m20 import trial,root,read
    base=read(root/'A/ticket.json')
    result={}
    for mode,safe in [('original',False),('guarded',True)]:
        key=mode+'-'+uuid.uuid4().hex
        result[mode]={}
        for worker in ('v1','v2'):
            folder='A' if not safe else 'M21'
            (root/folder).mkdir(exist_ok=True,parents=True)
            result[mode][worker]=trial(folder,worker,key,base,uuid.uuid4().hex[:16],suffix=worker)
    return result

def main(d):
    if d['op']=='reproduce':return reproduce()
    if d['op']=='audit':
        if d.get('slow_probe'):time.sleep(.62)
        return dict(issue=guard(d),review=review(d))
    run_id=d['id']
    def cmd(*ops):return run(17,db=d['db'],commands=ops)['replies'][0]
    now=cmd(['read',run_id])
    version=cmd(['version',run_id])
    if d['op']=='suggest':
        obsolete=cmd(['candidate',run_id])
        return dict(candidate=run_id if now=='queued' and obsolete else None,state_version=version)
    if d['op']!='confirm':raise ValueError('Операция')
    if version!=d.get('state_version',version):return dict(code=409)
    if now!='queued':return dict(code=409)
    allow=run(13,action='write',revision=run_id,approved=d['approved'],live=d['live'])
    if not allow['allow']:return dict(code=403)
    claimed=cmd(['claim',run_id]) if d.get('before_write')=='claim' else None
    return dict(code=cmd(['cancel',run_id,d['key'],version]),claimed=claimed)
if __name__=='__main__':print(json.dumps(main(json.load(sys.stdin))))
