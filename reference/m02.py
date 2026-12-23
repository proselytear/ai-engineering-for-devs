"""Generate one response or identify one explicit recording."""
from pathlib import Path
import os,datetime, hashlib, json, sys, time, http.client, uuid

def ask(q):
    if not q.get('live'):
        from_bank=json.loads(Path('measure/examples.json').read_text())
        record=next((x for x in from_bank if x['prompt']==q['prompt']),None)
        if record and not q.get('choices'):return dict(record,mode='replay')
        return dict(error='no_recording')
    model="qwen2.5-coder:7b"
    req=dict(prompt=q["prompt"],model=model,stream=False,options=dict(temperature=0,num_predict=48,num_ctx=4096,seed=30))
    if q.get('choices'):
        req['format']={'type':'string','enum':q['choices']}
    c=http.client.HTTPConnection('127.0.0.1',int(os.getenv('CI_OLLAMA_PORT','11434')),timeout=140)
    start=time.perf_counter()
    evidence=dict(id=uuid.uuid4().hex,at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  prompt_sha256=hashlib.sha256(q['prompt'].encode()).hexdigest(),
                  model=model,params=req['options'],status='failed',tokens_in=None,tokens_out=None)
    try:
        c.request('POST','/api/generate',json.dumps(req).encode(),{'Content-Type':'application/json'})
        r=c.getresponse()
        if r.status!=200:return dict(error='http',status=r.status,attempt=evidence['id'])
        a=json.load(r)
        evidence.update(tokens_in=a.get('prompt_eval_count'),tokens_out=a.get('eval_count'))
        if not a.get('done'):return dict(error='incomplete',attempt=evidence['id'])
        answer=a['response']
        if not answer.strip():return dict(error='empty',attempt=evidence['id'])
        if q.get('choices'):
            answer=json.loads(answer)
            if answer not in q['choices']:return dict(error='invalid',attempt=evidence['id'])
        evidence.update(status='ok',model=a['model'],answer_sha256=hashlib.sha256(answer.encode()).hexdigest())
        durations={field[:-9]+'_ms':a[field]/1e6 if a.get(field)!=None else None for field in ('load_duration','prompt_eval_duration','eval_duration')}
        evidence.update(durations)
        return dict(prompt=q['prompt'],answer=answer,mode='live',model=a['model'],params=req['options'],
                    tokens_in=a.get('prompt_eval_count'),tokens_out=a.get('eval_count'),ms=round((time.perf_counter()-start)*1000,3),
                    attempt=evidence['id'],stop=a.get('done_reason'),**durations)
    except (OSError,http.client.HTTPException):
        return dict(error='unavailable',attempt=evidence['id'])
    except (ValueError,TypeError,KeyError):
        return dict(error='invalid',attempt=evidence['id'])
    finally:
        c.close()
        evidence['ms']=round((time.perf_counter()-start)*1000,3)
        Path('var').mkdir(exist_ok=True)
        with Path('var/inference.jsonl').open('a') as log:
            log.write(json.dumps(evidence)+'\n')

if __name__=="__main__":print(json.dumps(ask(json.load(sys.stdin))))
