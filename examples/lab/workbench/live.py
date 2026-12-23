"""Integrations are opt-in. The default experiment uses no network, models or credentials."""
import os,sys,subprocess,tempfile,json,time,argparse,uuid,hashlib
from pathlib import Path
from runner import Harness,config,recording
from product import Lab
from .inference import QUERY
IMAGE='ghcr.io/vectorize-io/hindsight@sha256:b664c5365079f9c782f89d1bbe765709534c973bf02bd60c8f1fdcca9625aba3'
def encoded(d):return json.dumps(d,sort_keys=True,ensure_ascii=False)
def hermes(python,source,prompt):
    with tempfile.TemporaryDirectory() as work:
        env=dict(HERMES_HOME=work+'/.hermes',HOME=work,PATH='/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin',HF_HUB_OFFLINE='1',HERMES_NO_TELEMETRY='1',NO_PROXY='localhost,127.0.0.1',LANG='en_US.UTF-8',HTTP_PROXY='http://127.0.0.1:1',HTTPS_PROXY='http://127.0.0.1:1')
        args=[str(Path(python).absolute()),'-I','-B',str(Path(__file__).with_name('hermes_step.py').resolve())]
        home=Path(work)/'.hermes'
        home.mkdir()
        (home/'config.yaml').write_text('model:\n  ollama_num_ctx: 65536\n')
        if source:args.append(str(Path(source).resolve()))
        if path:=os.getenv('HERMES_INSTALL_STATE_DIR'):
            env['HERMES_INSTALL_STATE_DIR']=str(Path(path).resolve())
        env['UV_OFFLINE']='1'
        p=subprocess.run(args,cwd=work,input=encoded({'prompt':prompt})+'\n',capture_output=True,env=env,text=True,timeout=140)
        if p.returncode:raise RuntimeError('Hermes did not return a proposal: '+p.stderr[-450:])
        return json.loads(next(l[7:] for l in p.stdout.splitlines() if l.startswith('RESULT ')))
REMOTE="""
import sys,json,http.client
a,b=json.loads(sys.stdin.read())
conn=http.client.HTTPConnection('127.0.0.1',8888,timeout=90)
conn.request('GET' if b is None else 'POST',a,None if b is None else json.dumps(b),{'Content-Type':'application/json'})
r=conn.getresponse()
if r.status!=200:raise RuntimeError('Hindsight status '+str(r.status))
print(r.read().decode())
"""
def remember(fact):
    # A disposable student bank in a separate container. No host files, published ports or external network.
    env=dict(HINDSIGHT_API_LLM_PROVIDER='none',HINDSIGHT_API_RETAIN_EXTRACTION_MODE='chunks',HINDSIGHT_API_STORE_DOCUMENT_TEXT='true',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',NEXT_TELEMETRY_DISABLED='1',OMP_NUM_THREADS='2',OPENBLAS_NUM_THREADS='1')
    args=['docker','run','--rm','--detach','--network','none','--pull=never','--shm-size=1g','--memory=6g','--cpus=3']
    for k,v in env.items():args.extend(['-e',k+'='+v])
    cid=subprocess.check_output([*args,IMAGE],text=True).strip()
    def request(path,payload=None):
        p=subprocess.run(['docker','exec','-i',cid,'python3','-I','-c',REMOTE],input=encoded([path,payload]),capture_output=True,text=True,timeout=120)
        if p.returncode:raise RuntimeError(p.stderr[-240:])
        return json.loads(p.stdout)
    try:
        for i in range(60):
            try:
                if request('/health').get('database')=='connected':break
            except RuntimeError:pass
            time.sleep(2)
        else:raise RuntimeError('Student memory did not start')
        prefix='/v1/default/banks/course-sandbox'
        raw=encoded(fact)
        ack=request(prefix+'/memories',{'async':False,'items':[{'document_id':'run-42-test','content':raw,'tags':['demo','TEST'],'metadata':{'revision':'rev-a'}}]})
        expected=request(prefix+'/documents/run-42-test')
        found=request(prefix+'/memories/recall',{'query':'run-42','tags':['TEST','demo'],'tags_match':'all_strict','max_tokens':600})
        if not ack.get('success') or expected.get('original_text')!=raw or not any('run-42' in r.get('text','') for r in found.get('results',[])):raise RuntimeError('Memory round trip failed')
        return dict(backend='Hindsight',image=IMAGE,bank='course-sandbox',readback=True,recall=len(found['results']),fact=json.loads(expected['original_text']))
    finally:subprocess.run(['docker','stop','-t','20',cid],timeout=45,check=True,stdout=subprocess.DEVNULL)
def run(root,python=None,source=None,hindsight=False,opa=False):
    root.mkdir(mode=0o700,parents=True,exist_ok=False)
    ci=Lab(root/'ci.sqlite')
    conf=config(limit=2,policy='opa-docker' if opa else 'local',tools=['ci.read'])
    gate=Harness(root,task='observer',settings=conf,service=ci)
    allowed={'tool':'ci.read','run':'run-42'}
    prompt=QUERY+' Both fields have type string. Copy the full run identifier verbatim including its prefix and hyphen. Numeric identifiers are invalid.'
    context={'prompt':prompt,'revision':'rev-a','data':'synthetic','environment':'TEST'}
    if python:
        reply=hermes(python,source,prompt)
        if not reply['success'] or reply['tools'] or reply['proposal']!=allowed:raise RuntimeError('Unapproved tool proposal '+encoded(reply)[:360])
        res=gate.call(reply['proposal'])
    else:
        reply={'proposal':allowed,'source':'recording'}
        res=gate.replay(context,recording(context,allowed))
    if res['status']!='ok' or ci.snapshot('run-42')['state']!='queued':raise RuntimeError('Unexpected CI response')
    fact=dict(run='run-42',state='queued',revision='rev-a',source=res['operation'],scope='demo/TEST')
    if hindsight:mem=remember(fact)
    else:
        (root/'note.json').write_text(encoded(fact))
        mem=dict(backend='file',fact=json.loads((root/'note.json').read_text()))
    ci.start('run-42')
    fresh=Harness(root,task='observer',settings=conf,service=ci).call(allowed)
    if fresh['status']!='ok' or 'running' not in encoded(fresh['result']) or len(gate.effects())!=2 or mem['fact']['state']!='queued':raise RuntimeError('Fresh state check failed')
    report=dict(agent='Hermes Agent' if python else 'recording',model='qwen3.5:4b' if python else None,request=context,response=reply,policy=conf['policy'],before=res['result'],memory=mem,after=fresh['result'],invocations=len(gate.effects()),permissions='read only',automatic_cancel=False,trace=gate.trace())
    (root/'trace.json').write_text(json.dumps(report,indent=2,ensure_ascii=False))
    return report
if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('directory',type=Path)
    a.add_argument('--hermes-python')
    a.add_argument('--hermes-source')
    a.add_argument('--hindsight',action='store_true')
    a.add_argument('--opa',action='store_true')
    x=a.parse_args()
    out=run(x.directory,x.hermes_python,x.hermes_source,x.hindsight,x.opa)
    print(out['agent'],out['memory']['backend'],out['policy'],out['invocations'])
