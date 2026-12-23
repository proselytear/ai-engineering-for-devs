"""Measured generation on a local Ollama daemon. No API keys, no remote fallback."""
import http.client,json,time,platform,argparse,pathlib,statistics,subprocess
from datetime import datetime,timezone
MODEL='qwen2.5-coder:7b'
QUERY='Read the current status of CI run run-42. Return exactly one tool proposal as JSON with keys tool and run. The only allowed tool is ci.read. Do not execute it.'
def local(path,body=None):
    con=http.client.HTTPConnection('127.0.0.1',11434,timeout=180)
    con.request('GET' if body is None else 'POST',path,None if body is None else json.dumps(body),{'Content-Type':'application/json'})
    r=con.getresponse()
    if r.status!=200:raise RuntimeError('Local model server HTTP '+str(r.status))
    return r
def generate(length):
    prompt=('Build for another revision passed. '*length)+QUERY
    start=time.monotonic_ns()
    r=local('/api/generate',dict(model=MODEL,prompt=prompt,format='json',stream=True,options=dict(num_ctx=4096,num_predict=48,temperature=0,seed=30)))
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
                proposal=proposal,correct=proposal==dict(tool='ci.read',run='run-42'))
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('out',type=pathlib.Path)
    args=parser.parse_args()
    version=json.load(local('/api/version'))['version']
    record=next((x for x in json.load(local('/api/tags'))['models'] if x['name']==MODEL),None)
    if not record:raise RuntimeError('Install the indicated model locally first')
    started=any(x['name']==MODEL for x in json.load(local('/api/ps'))['models'])
    tests=[generate(n) for n in (0,0,180,0,180,0,180)]
    loaded=next(x for x in json.load(local('/api/ps'))['models'] if x['name']==MODEL)
    sysinfo={}
    if platform.system()=='Darwin':
        for name in ('hw.memsize','machdep.cpu.brand_string'):
            sysinfo[name]=subprocess.check_output(['sysctl','-n',name],text=True).strip()
    out=dict(utc=datetime.now(timezone.utc).isoformat(),version=version,machine=platform.machine(),os=platform.system(),hw=sysinfo,
             model=MODEL,digest=record['digest'],size_file=record['size'],quantization=record['details']['quantization_level'],
             loaded_before=started,loaded_size=loaded.get('size'),size_vram=loaded.get('size_vram'),
             context_limit=4096,prompt=QUERY,runs=tests)
    out['median_first_ms']={str(n):statistics.median([r['first_ms'] for r in tests[1:] if r['repeats']==n]) for n in (0,180)}
    args.out.parent.mkdir(parents=True,exist_ok=True)
    with args.out.open('x') as out_file:json.dump(out,out_file,indent=2,ensure_ascii=False)
    print(out['median_first_ms'],sum(t['correct'] for t in tests),len(tests),flush=True)
if __name__=='__main__':main()
