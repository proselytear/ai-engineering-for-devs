from pathlib import Path
import hashlib,secrets,math,platform,json,os,re,sys,time,subprocess,shutil
from concurrent.futures import ThreadPoolExecutor
def capacity(q):
    cfg=json.loads(Path('infra/limits.json').read_text())
    if 'pool_mib' in q:
        cfg.update(parameters=2147483648,bits=4,reserve_mib=896,kv_bytes=98304,tokens=4096)
    weights=math.ceil(cfg['parameters']*cfg['bits']/8/1048576)
    kv=math.ceil(cfg['kv_bytes']*q.get('tokens',cfg['tokens'])/1048576)
    free=q.get('pool_mib',cfg['pool_mib'])-cfg['reserve_mib']-weights
    slots=max(0,min(free//kv,cfg['operator_limit']))
    route='local' if slots and q.get('available',True) else ('alternate' if q.get('public') and q.get('alternate') and q.get('quality_ok',True) and q.get('cost_ok',True) else 'stop')
    out=dict(weights_mib=weights,kv_mib=kv,slots=slots,route=route,
             config=hashlib.sha256(Path('infra/limits.json').read_bytes()).hexdigest())
    if q.get('schedule') and slots and route=='local':
        def imitate(_):
            a=time.monotonic_ns()
            time.sleep(.06)
            return [a,time.monotonic_ns()]
        with ThreadPoolExecutor(max_workers=slots) as ex:out['intervals']=list(ex.map(imitate,[0,1]))
    if not q.get('measure'):return out
    host=dict(os=platform.system(),machine=platform.machine(),cpu=os.cpu_count(),disk_free=shutil.disk_usage('.').free)
    if sys.platform=='darwin':host['ram_bytes']=int(subprocess.check_output(['sysctl','-n','hw.memsize']))
    elif sys.platform=='linux':host['ram_bytes']=int(re.search('MemTotal: +([0-9]+)',Path('/proc/meminfo').read_text())[1])*1024
    sample=q.get('sample','trace-'+secrets.token_hex(5))
    out.update(host=host,mode='live' if q.get('live') else 'fixture',sample=sample,
               params=dict(tokens=cfg['tokens'],reserve_mib=cfg['reserve_mib'],temperature=0,seed=30))
    if not q.get('live'):
        out['examples_ms']=[500,220,430]
        return out
    if route!='local':raise ValueError('Нет допуска к запуску')
    from ollama_io import local,MODEL,generate
    out['warm']=any(m['name']==MODEL for m in json.load(local('/api/ps'))['models'])
    out['single']=[generate(32,sample),generate(32,sample)]
    queued=time.monotonic()
    def one(i):
        start=time.monotonic()
        result=generate(32,sample)
        return dict(queued=queued,start=start,wait_ms=(start-queued)*1000,finish=time.monotonic(),sample=result)
    with ThreadPoolExecutor(max_workers=slots) as ex:out['pair']=list(ex.map(one,[0,1]))
    m=next(m for m in json.load(local('/api/ps'))['models'] if m['name']==MODEL)
    out.update(model=m['name'],digest=m['digest'],size=m['size'],vram=m.get('size_vram'))
    return out
if __name__=='__main__':print(json.dumps(capacity(json.load(sys.stdin))))
