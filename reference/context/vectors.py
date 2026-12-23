import subprocess,json
IMAGE='ghcr.io/vectorize-io/hindsight@sha256:b664c5365079f9c782f89d1bbe765709534c973bf02bd60c8f1fdcca9625aba3'
EMBED="""import sys,json
from pathlib import Path
from sentence_transformers import SentenceTransformer
snap=next((Path.home()/'.cache/huggingface/hub/models--BAAI--bge-small-en-v1.5/snapshots').iterdir())
model=SentenceTransformer(str(snap),device='cpu',local_files_only=True)
print(json.dumps(model.encode(json.load(sys.stdin),normalize_embeddings=True).tolist()))
"""
def rank(entries,q):
    d={r['path']:r for r in entries}
    inputs=entries if q.get('scope')=='project' else [d['docs/search/policy.md'],d['docs/search/logs.md']]
    texts=[q['query']]+[r['text'] for r in inputs]
    if q.get('live'):
        p=subprocess.run(['docker','run','--rm','--network','none','--pull=never','-i','--cpus=2','--memory=3g','-e','HF_HUB_OFFLINE=1','-e','OMP_NUM_THREADS=2','--entrypoint','python3',IMAGE,'-I','-c',EMBED],input=json.dumps(texts),text=True,capture_output=True,timeout=140,check=True)
        question,*vectors=json.loads(p.stdout.splitlines()[-1]);mode='live'
    else:
        if texts!=['Who can cancel a queued job?', 'Only an engineer may stop an obsolete build that is waiting for a worker.', 'The audit log keeps the start time and worker revision.']:return {'error':'no_recording'}
        question,vectors=[.8,.6],[[1,0],[0,1]];mode='example'
    scores=[sum(x*y for x,y in zip(question,v)) for v in vectors]
    ranking=sorted(range(len(inputs)),key=lambda i:-scores[i])
    return dict(hits=[inputs[i] for i in ranking[:4]],scores=scores,mode=mode,dimension=len(question))
