"""One loopback HTTP service per isolated queue, with a separate effect receiver."""
import contextlib,http.client,http.server,json,os,sqlite3,subprocess,sys,threading,uuid
from pathlib import Path
from client.request import request
from cancel_guard import allowed
from app.cancel import migrate,cancel
from app.queue import queue
from m07 import candidates

def connect(path):
    p=Path(path).resolve()
    if not p.is_relative_to(Path('var').resolve()) or not p.is_file() or p.samefile('var/ci.db'):
        raise ValueError('copy under var')
    c=sqlite3.connect(p,timeout=10)
    migrate(c)
    c.executescript("""
    create table if not exists effects(seq integer primary key,id text,kind text);
    create unique index if not exists delivered_once on effects(id) where kind='notify';
    create table if not exists observed_drop(k text primary key,id text,code integer,ref text);
    """)
    return c

def receiver(path,item,kind):
    # A successfully spawned process acknowledges its own work or delivery.
    with contextlib.closing(connect(path)) as c, c:
        if kind=='notify':
            return c.execute("insert or ignore into effects(id,kind) select id,'notify' from outbox where id=?",(item,)).rowcount
        if kind!='start':raise ValueError(kind)
        return c.execute("insert into effects(id,kind) values(?,'start')",(item,)).rowcount

def consume(path,item,kind):
    return int(subprocess.check_output([sys.executable,'-B',__file__,'--receiver',str(path),item,kind],timeout=10))

def move(path,cmd):
    op,run,*tail=cmd
    if op=='candidate':
        with contextlib.closing(connect(path)):pass
        rows=queue(dict(op='list'),path)['rows']
        return run in {v['id'] for v in candidates(rows)},None
    with contextlib.closing(connect(path)) as c, c:
        c.execute('begin immediate')
        row=c.execute('select state,state_version from runs where id=?',(run,)).fetchone()
        if not row:return 404,None
        if op=='read':return row[0],None
        if op=='version':return row[1],None
        if op=='cancel':
            obj=request(run,tail[0])
            assert obj['build']==run
            key=obj['key']
            expected=tail[1] if len(tail)>1 else row[1]
            return cancel(c,run,key,expected,allowed)
        if op=='finish':
            return c.execute("update runs set state='done',state_version=state_version+1 where id=? and state='running'",(run,)).rowcount,None
        if op in ('claim','take'):
            rows=c.execute("update runs set state='running',state_version=state_version+1 where id=? and state='queued'",(run,)).rowcount
        elif op!='deliver':
            raise ValueError(op)
    if op=='deliver':return consume(path,run,'notify'),None
    if op=='claim' and rows==1:
        consume(path,run,'start')
    return rows,None

class Endpoint(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_POST(self):
        if self.path!='/command':
            self.send_error(404);return
        cmd=json.loads(self.rfile.read(int(self.headers['content-length'])))
        drop=cmd[0]=='drop'
        if drop:cmd[0]='cancel'
        result,ref=move(self.server.db,cmd)
        if drop:
            # Observe the committed receipt on a new connection before closing the socket.
            with contextlib.closing(sqlite3.connect(self.server.db)) as observer, observer:
                count=observer.execute('insert or ignore into observed_drop select k,id,code,ref from receipts where k=? and id=? and code=200',(cmd[2],cmd[1])).rowcount
                if count!=1:raise RuntimeError('Отсутствует первая квитанция')
            self.close_connection=True
            return
        status=result if cmd[0]=='cancel' or result==404 else 200
        data=json.dumps(dict(reply=result,proof=ref,pid=os.getpid())).encode()
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers();self.wfile.write(data)

@contextlib.contextmanager
def serve(path):
    with http.server.HTTPServer(('127.0.0.1',0),Endpoint) as srv:
        srv.db=path
        thread=threading.Thread(target=srv.serve_forever,args=(.01,),daemon=True)
        thread.start()
        try:yield srv.server_port
        finally:srv.shutdown();thread.join()

def call(port,cmd):
    con=http.client.HTTPConnection('127.0.0.1',port,timeout=15)
    try:
        con.request('POST','/command',json.dumps(cmd).encode(),{'Content-Type':'application/json'})
        try:resp=con.getresponse()
        except http.client.RemoteDisconnected:
            if cmd[0]!='drop':raise
            return dict(reply=None,proof=None,http=None)
        return dict(json.load(resp),http=resp.status)
    finally:con.close()

def scenario(d):
    with serve(d['db']) as port:
        out=[call(port,cmd) for cmd in d['commands']]
    return {'replies':[v['reply'] for v in out],'proofs':[v['proof'] for v in out],'http':[v['http'] for v in out]}

if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--receiver':
        print(receiver(*sys.argv[2:]))
    else:print(json.dumps(scenario(json.load(sys.stdin))))
