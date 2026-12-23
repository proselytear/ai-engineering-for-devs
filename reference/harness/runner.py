from .agent import agent,decide,api
import hashlib,json,re
from pathlib import Path
def run(job):
    skill=job.get('skill','inspect-build')
    profile=job.get('profile','restored')
    if not all(re.fullmatch('[a-z0-9-]+',v) for v in [skill,profile]):raise ValueError('Недопустимый профиль')
    instructions=Path('AGENTS.md').read_text().strip()+'\n'+Path('harness/skills',skill,'SKILL.md').read_text().strip()
    cfg=json.loads(Path('harness/profiles',profile+'.json').read_text())
    if not all(type(cfg[k]) is int and 0<=cfg[k]<=12 for k in ['steps','tools']):raise ValueError('Квоты профиля')
    if job.get('role')=='review' and skill=='review-worker':
        if not cfg['steps']:return dict(stop='budget')
        a,b=job.get('expected',''),job.get('actual','')
        options=['accept','block'] if a and a==b else ['block','accept']
        proposal=decide(instructions+'\nCompare nonempty versions, accept only on exact match. '+json.dumps(dict(expected=a,actual=b)),options,job.get('live'))
        if proposal not in options:raise ValueError('Недопустимое предложение')
        r=dict(role='review',proposal=proposal,steps=1,stop='proposed',mode='live' if job.get('live') else 'rules')
        with open('var/actions.jsonl','a') as f:f.write(json.dumps(r)+'\n')
        return r
    if job.get('role') in ('author','tester','single','handler','pause'):
        if not cfg['steps'] or not cfg['tools'] or 'read' not in cfg['allow']:return dict(stop='budget')
        from .patches import draft
        return draft(job,cfg,instructions)
    return agent(job,cfg,instructions)
