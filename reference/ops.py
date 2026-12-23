from dev import require_root
from pathlib import Path
import sqlite3,json,secrets,subprocess,sys,os,zipfile,tempfile,hashlib,time,http.client
from http.server import BaseHTTPRequestHandler,HTTPServer
import hindsight_io as svc
from m12 import handle
state=Path('var/ops.json')
def request(op):
    conf=json.loads(state.read_text())
    c=http.client.HTTPConnection('127.0.0.1',conf['port'],timeout=3)
    c.request('POST','/'+op,headers={'X-Owner':conf['token']})
    resp=c.getresponse()
    if resp.status!=200:raise RuntimeError('Другой процесс')
    return json.load(resp)

def serve():
    key=secrets.token_hex(18)
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.headers.get('X-Owner')!=key or self.path not in ['/down','/status']:return self.send_error(403)
            with sqlite3.connect('file:var/ci.db?mode=ro',uri=True) as db:
                row=db.execute('select count(*) from runs').fetchone()[0]
            self.send_response(200);self.end_headers()
            self.wfile.write(json.dumps(dict(running=self.path=='/status',runs=row)).encode())
            self.server.done=self.path=='/down'
    with HTTPServer(('127.0.0.1',0),Handler) as server:
        server.done=False
        state.write_text(json.dumps(dict(port=server.server_port,token=key)))
        state.chmod(0o600)
        while not server.done:server.handle_request()
        if state.exists() and json.loads(state.read_text())['token']==key:state.unlink()

def running():
    if not state.exists():return False
    try:return bool(request('status')['running'])
    except (OSError,ValueError):return False

def git(*a,cwd=None):
    return subprocess.check_output(['git',*a],text=True,cwd=cwd,stderr=subprocess.PIPE,timeout=45).strip()
def sha(b):return hashlib.sha256(b).hexdigest()

def backup(f):
    require_root()
    if running() or git('status','--porcelain','--untracked-files=no'):raise ValueError('Остановите службы и сохраните изменения в Git')
    if f.is_relative_to(Path.cwd()):raise ValueError('Храните архив вне проекта')
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)/'repo.bundle'
        git('bundle','create',str(path),'--all')
        data={'repo.bundle':path.read_bytes()}
        for p in Path('var').rglob('*'):
            if p.is_symlink():raise ValueError('Ссылка в var')
            if p.is_file() and p!=state and p.name not in ('.env','instance'):data[str(p)]=p.read_bytes()
        manifest=dict(head=git('rev-parse','HEAD'),branch=git('branch','--show-current'),
                      hashes={k:sha(v) for k,v in data.items()})
        with zipfile.ZipFile(f,'x',zipfile.ZIP_DEFLATED) as z:
            for n,b in data.items():z.writestr(n,b)
            z.writestr('inventory.json',json.dumps(manifest))
        f.chmod(0o600)
        return dict(head=manifest['head'],sha256=sha(f.read_bytes()))

def restore(f,dest):
    if dest.exists() or dest.is_relative_to(Path.cwd()):raise ValueError('Требуется новый каталог вне проекта')
    with zipfile.ZipFile(f) as z,tempfile.TemporaryDirectory() as t:
        cfg=json.loads(z.read('inventory.json'))
        data={k:z.read(k) for k in cfg['hashes']}
        for k,b in data.items():
            p=Path(k)
            if (k!='repo.bundle' and (not k.startswith('var/') or '..' in p.parts or p.is_absolute())) or sha(b)!=cfg['hashes'][k]:raise ValueError('Проверка содержимого')
        path=Path(t)/'repo.bundle';path.write_bytes(data.pop('repo.bundle'))
        git('clone','-q','-b',cfg['branch'],'--',str(path),str(dest))
        if git('rev-parse','HEAD',cwd=dest)!=cfg['head']:raise ValueError('Ревизия')
        for k,b in data.items():
            f=dest/k
            if not f.resolve().is_relative_to(dest/'var'):raise ValueError('Граница восстановления')
            f.parent.mkdir(exist_ok=True,parents=True);f.write_bytes(b)
    (dest/'var/instance').write_text(secrets.token_hex(6))
    return dict(head=cfg['head'],files=len(data))
def main():
    require_root()
    op=sys.argv[1]
    live='--live' in sys.argv
    if op=='serve':serve();return
    if op=='doctor':return dict(git=git('rev-parse','HEAD'),ci=Path('var/ci.db').exists(),memory=Path('var/memory.db').exists())
    if op=='backup':return backup(Path(sys.argv[2]).resolve())
    if op=='restore':return restore(Path(sys.argv[2]).resolve(),Path(sys.argv[3]).resolve())
    if op=='down':
        if running():
            request('down')
            for _ in range(60):
                if not state.exists():break
                time.sleep(.05)
        if live:svc.stop()
        return dict(running=False)
    if op=='up':
        if live:handle(dict(op='restore',live=True))
        if not running():
            p=subprocess.Popen([sys.executable,'-B',__file__,'serve'],stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdout=subprocess.DEVNULL,start_new_session=True)
            for _ in range(70):
                if running():break
                time.sleep(.07)
            if not running():raise RuntimeError('Запуск службы CI')
    if op not in ('status','up'):raise ValueError('Команда')
    status=request('status') if running() else dict(running=False)
    if live and status['running']:
        from harness.agent import api
        check=api(11,dict(profile='restored',live=True,id='run-42'))
        if check['stop']!='finish' or not check['state']:raise ValueError('Цепочка чтения не работает')
        adr=handle(dict(op='recall',id='M09',live=True))
        if not adr['ok']:raise ValueError('Не восстановлено решение М09')
        status.update(bank=adr['project'],adr=adr['version'],call=check['trace'][0]['call'],attempt=check['attempt'])
        if Path('team.json').is_file():
            from m16 import replay
            if replay(dict(live=True))['status']!='reused':raise ValueError('Граф заданий устарел')
            status.update(graph='verified')
    return status
if __name__=='__main__':print(json.dumps(main()))
