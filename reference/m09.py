"""Reproduce a stale read deterministically. Each command runs in its own process."""
import json,os,sqlite3,subprocess,sys
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
from app.cancel import migrate,cancel

def snapshot(db,rid):
    return db.execute('select state,state_version from runs where id=?',(rid,)).fetchone()

def handler(path,q):
    rid,key,op=q['id'],q['key'],q['op']
    with closing(sqlite3.connect(path)) as db:
        state,version=snapshot(db,rid)
        print(json.dumps(dict(read=state,version=version)),flush=True)
        if input()!='go':raise ValueError('Ожидался сигнал на запись')
        with db:
            db.execute('begin immediate')
            if q['strategy']=='naive':
                if state!='queued':return 409,None
                target='running' if op=='claim' else 'cancelled'
                db.execute('update runs set state=?,state_version=state_version+1 where id=?',(target,rid))
                if op=='cancel':
                    db.execute('insert into outbox values(?,?)',(rid,key))
                    return 200,key
            elif op=='cancel':
                return cancel(db,rid,key,version,lambda s:s=='queued')
            else:
                if q['strategy']=='fifo':
                    if snapshot(db,rid)[0]!='queued':return 409,None
                    db.execute("update runs set state='running',state_version=state_version+1 where id=?",(rid,))
                else:
                    won=db.execute("""update runs set state='running',state_version=state_version+1
                                      where id=? and state='queued' and state_version=?""",(rid,version)).rowcount
                    if not won:return 409,None
        with db:db.execute("insert into trial_events values(?,'start')",(rid,))
        return 200,None

def test(q):
    rid=q['id']
    with TemporaryDirectory() as tmp, closing(sqlite3.connect('file:var/ci.db?mode=ro',uri=True)) as src:
        path=Path(tmp)/'trial.db'
        with closing(sqlite3.connect(path)) as db:
            src.backup(db)
            migrate(db)
            db.execute('create table trial_events(id text,kind text)')
            db.commit()
            first=snapshot(db,rid)[0]
            trace=[];claims=[];pids=[];reads=[];codes=[];witness=[]
            def start(op):
                p=subprocess.Popen([sys.executable,'-B',__file__,'worker',str(path)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
                def send(msg):
                    p.stdin.write(msg+'\n')
                    p.stdin.flush()
                send(json.dumps(dict(q,op=op)))
                reads.append(dict(op=op,**json.loads(p.stdout.readline())))
                return p,send
            order=q['order']
            # Pause the competing process after its SELECT. FIFO processes reads in order.
            parked=start(order[1]) if len(order)>1 and order[1]!=order[0] and q['strategy']!='fifo' else None
            try:
                for i,op in enumerate(order):
                    p,send=parked if parked and i==1 else start(op)
                    with p:
                        send('go')
                        if p.stdout.readline().strip()!='committed':raise ValueError('Нет сигнала после фиксации')
                        lose=op=='cancel' and 'cancel' in order[i+1:] and 'cancel' not in order[:i]
                        if op=='cancel':
                            pids.append(p.pid)
                            receipt=db.execute('select k,id,code,ref from receipts where k=? and id=?',(q['key'],rid)).fetchone()
                            if receipt:witness.append(receipt)
                        send('drop' if lose else 'reply')
                        reply=json.loads(p.stdout.readline())
                        if op=='cancel':
                            codes.append(reply['code'])
                            if lose:
                                assert reply['receipt'] is None and reply['code'] is None
                                if receipt:claims.append(receipt[3])
                            elif reply['receipt']:claims.append(reply['receipt'])
                        trace.append((op,snapshot(db,rid)[0]))
            finally:
                if parked and parked[0].poll() is None:
                    parked[0].kill()
                    parked[0].wait()
            starts=db.execute("select count(*) from trial_events where id=? and kind='start'",(rid,)).fetchone()[0]
            notices=db.execute('select count(*) from outbox where id=?',(rid,)).fetchone()[0]
            return dict(initial=first,state=snapshot(db,rid)[0],starts=starts,notices=notices,
                        confirmations=claims,trace=trace,handlers=pids,reads=reads,codes=codes,witness=witness)

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='worker':
        code,ref=handler(sys.argv[2],json.loads(input()))
        print('committed',flush=True)
        if input()=='drop':code=ref=None
        print(json.dumps(dict(code=code,receipt=ref,pid=os.getpid())))
    else:print(json.dumps(test(json.load(sys.stdin))))
