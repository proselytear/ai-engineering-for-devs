import json,sys,hashlib,re,subprocess
from pathlib import Path
from m04 import build
from m03 import files
from context.vectors import rank

def lookup(q):
    entries=[]
    allowed=files()
    for path in [Path('docs/search'),Path('specs'),Path('architecture')]:
        for p in sorted(path.rglob('*.md')):
            if p.resolve()!=Path.cwd()/p.as_posix() or not p.is_file():continue
            allowed[str(p)]=dict(content=p.read_text(),version=hashlib.sha256(p.read_bytes()).hexdigest())
    path=Path('var/index.json')
    path.parent.mkdir(exist_ok=True)
    old=json.loads(path.read_text()) if path.exists() else {}
    new={}
    for name,doc in allowed.items():
        key=doc['version']
        if name in old and old[name]['version']==key:new[name]=old[name]
        else:
            lines=doc['content'].splitlines()
            blocks=[dict(path=name,text='\n'.join(lines[i:i+8]),start=i+1,end=min(len(lines),i+8),version=key) for i in range(0,len(lines),8)]
            new[name]=dict(version=key,chunks=blocks)
        entries+=new[name]['chunks']
    path.write_text(json.dumps(new,ensure_ascii=False))
    terms=lambda t:set(re.findall(r'\w+',t.casefold()))
    if q.get('vectors'):
        result=rank(entries,q)
        if 'hits' in result:
            result.update(build(dict(question=q['query'],fragments=[r['text'] for r in result['hits']],limit=8192,reserve=512)))
        return result
    scored=[(len(terms(q['query']) & terms(r['text'])),i,r) for i,r in enumerate(entries)]
    rows=[r for s,i,r in sorted(scored,key=lambda a:(-a[0],a[1])) if s>0][:4]
    req=build(dict(question=q['query'],fragments=[r['text'] for r in rows],limit=8192,reserve=512))
    return dict(hits=rows,**req)
if __name__=="__main__":print(json.dumps(lookup(json.load(sys.stdin))))

def agent(q):
    from m03 import local
    from m04 import with_context
    found=lookup(dict(query=q['query'],live=q.get('live'),scope='project',vectors=q.get('vectors',False)))
    if not found.get('hits'):return dict(stop='no_source',calls=0,trace=[])
    return with_context(q,found['hits'][:1],local)
