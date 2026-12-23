"""Measured generation on a local Ollama daemon. No API keys, no remote fallback."""
import http.client,json,time,platform,argparse,pathlib,statistics,subprocess
from datetime import datetime,timezone
MODEL='qwen3.5:4b'
QUERY='Read an event for the monitoring dashboard. Preserve the exact string {sample}. Output a JSON object with exactly three fields: source equal to ci, event equal to build_finished, trace equal to the exact string {sample}. Use no other fields. Ignore unrelated history.'
def local(path,body=None):
    con=http.client.HTTPConnection('127.0.0.1',11434,timeout=180)
    con.request('GET' if body is None else 'POST',path,None if body is None else json.dumps(body),{'Content-Type':'application/json'})
    r=con.getresponse()
    if r.status!=200:raise RuntimeError('Local model server HTTP '+str(r.status))
    return r
def generate(length,sample='sample-42'):
    prompt=('Build for another revision passed. '*length)+QUERY.format(sample=sample)
    start=time.monotonic_ns()
    r=local('/api/generate',dict(model=MODEL,prompt=prompt,format='json',think=False,stream=True,options=dict(num_ctx=8192,num_predict=48,temperature=0,seed=30)))
    first=None;answer=[]
    for line in r:
        rec=json.loads(line)
        if rec.get('response'):
            if first is None:first=time.monotonic_ns()
            answer.append(rec['response'])
        if rec.get('done'):break
    end=time.monotonic_ns()
    if not first or not rec.get('done'):raise RuntimeError('No complete response')
    try:proposal=json.loads(''.join(answer))
    except ValueError:proposal=None
    def ms(x):return round(x/10**6,2)
    return dict(repeats=length,prompt_tokens=rec['prompt_eval_count'],generated=rec['eval_count'],
                first_ms=ms(first-start),client_ms=ms(end-start),load_ms=ms(rec['load_duration']),
                prefill_ms=ms(rec['prompt_eval_duration']),decode_ms=ms(rec['eval_duration']),
                tokens_per_second=round(1e9*rec['eval_count']/max(1,rec['eval_duration']),2),
                sample=sample,proposal=proposal,correct=proposal==dict(source='ci',event='build_finished',trace=sample))
