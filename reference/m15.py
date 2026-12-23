from pathlib import Path
from m13 import gate,revision
from m12 import handle,basis
import json,re,hashlib,subprocess,sys,os
PYTHON="python:3.12.10-slim-bookworm@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db"
WORK=r"""
import os,json,sys
from pathlib import Path
x=json.load(sys.stdin)
if x.get("probe"):
    print(json.dumps(dict(socket=Path('/var/run/docker.sock').exists(),
        visible=Path('/copy/../outside').exists(),root=os.access('/',os.W_OK),
        networks=sorted(p.parent.name for p in Path('/sys/class/net').glob('*/flags') if int(p.read_text(),16)&1))))
else:
    with Path(x['name']).open('x') as out:
        out.write(x['body']);out.flush();os.fsync(out.fileno())
    if x['crash']:os._exit(27)
"""
def worker(folder,live,data):
    if folder.is_symlink():raise ValueError("Недопустимый каталог")
    command=[sys.executable,'-IB','-c',WORK]
    if live:
        command=['docker','run','--rm','--pull=never','--network=none','--read-only','--cap-drop=ALL','--security-opt=no-new-privileges','--user',f'{os.getuid()}:{os.getgid()}','--memory=128m','--pids-limit=40','-i','-v',f'{folder.resolve()}:/copy','-w','/copy',PYTHON,'python','-IB','-c',WORK]
    if live and data.get('probe'):
        import secrets,time
        name='ci-probe-'+secrets.token_hex(10)
        command[2:2]=['--name',name]
        with subprocess.Popen(command,cwd=folder,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) as proc:
            try:
                for _ in range(60):
                    meta=subprocess.run(['docker','inspect','--type=container',name],capture_output=True,text=True,timeout=10)
                    if meta.returncode==0:break
                    time.sleep(.1)
                if meta.returncode:raise RuntimeError('Контейнер не найден')
                info=json.loads(meta.stdout)[0]
                out,err=proc.communicate(json.dumps(data),timeout=45)
                if proc.returncode:raise RuntimeError('Контейнер недоступен')
                probe=json.loads(out)
                cfg=info['HostConfig']
                probe.update(container=info['Id'],image=info['Config']['Image'],user=info['Config']['User'],
                             readonly=cfg['ReadonlyRootfs'],network=cfg['NetworkMode'],pids=cfg['PidsLimit'],
                             memory=cfg['Memory'],caps=cfg['CapDrop'],options=cfg['SecurityOpt'],
                             mounts=[m['Destination'] for m in info['Mounts'] if m.get('RW')])
                return subprocess.CompletedProcess(command,0,json.dumps(probe),err)
            finally:
                if proc.poll() is None:proc.communicate('',timeout=20)
    r=subprocess.run(command,cwd=folder,input=json.dumps(data),text=True,capture_output=True,timeout=45,env=None if live else {})
    if r.returncode not in (0,27):raise RuntimeError('Исполнитель недоступен')
    return r
def process(q):
    key=q['key'];live=q.get('live',False)
    if not re.fullmatch('[a-z0-9-]{1,28}',key):raise ValueError('Ключ')
    root=Path('var/jobs',key)
    if root.resolve()!=Path.cwd()/root:raise ValueError("Ссылка")
    job=root/'client.json'
    body=json.dumps(dict(build=q['build'],key=key),sort_keys=True)
    version=hashlib.sha256(body.encode()).hexdigest()
    base=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
    rev=revision(base,'client.json',body,'student',q['build'])
    if q.get('op')=='plan':return dict(key=key,build=q['build'],base=base,body=body,revision=rev)
    proof=basis(live,q.get('bank'))
    if not proof or q.get('subject','student')!='student':return dict(status='denied')
    prev=handle(dict(op='recall',id='job-'+key,live=live))
    if job.is_symlink():raise ValueError('Недопустимая ссылка')
    if prev['ok'] and (not job.exists() or prev['version']!=version):return dict(status='conflict')
    if job.exists() and job.read_text()!=body:return dict(status='conflict')
    right=gate(dict(action='write',revision=rev,base=base,approved=q.get('approved',''),project=q.get('project','ci'),
                    target=q.get('target','client.json'),live=live,attempt=key,build=q['build'],
                    adr=proof['adr'],contract=proof['contract'],outage=q.get('outage',False)))
    if not right['allow']:return dict(status='denied')
    if job.exists():
        status='verified' if prev['ok'] else 'recovered'
    else:
        root.mkdir(parents=True,exist_ok=True)
        status='created'
        (root.parent/'outside').touch()
        probe=json.loads(worker(root,True,dict(probe=True)).stdout) if live else None
        if live and (probe['socket'] or probe['visible'] or probe['root'] or probe['networks']!=['lo']):raise ValueError('Граница исполнителя')
        r=worker(root,live,dict(name='client.json',body=body,crash=q.get('crash',False)))
        if r.returncode==27:return dict(status='lost',probe=probe)
    if not prev['ok']:handle(dict(op='remember',id='job-'+key,source=str(job),fact='Задание сохранено один раз',version=version,live=live))
    return dict(status=status,version=version)
if __name__=='__main__':print(json.dumps(process(json.load(sys.stdin))))
