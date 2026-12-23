"""One CI database, one requesting client. Caller owns BEGIN IMMEDIATE and commit."""
import uuid

def migrate(c):
    c.execute('create table if not exists receipts(k text primary key,id text,code integer,ref text)')
    c.execute('create table if not exists outbox(id text primary key,ref text)')

def eligible(row,expected):
    return row['state']=='queued' and row['state_version']==expected

def cancel(c,run,key,expected,allowed):
    if not c.in_transaction:raise ValueError('begin immediate before cancel')
    seen=c.execute('select id,code,ref from receipts where k=?',(key,)).fetchone()
    if seen:
        if seen[0]!=run:return 409,None
        return seen[1],seen[2]
    row=c.execute('select state,state_version from runs where id=?',(run,)).fetchone()
    if row is None:return 404,None
    if not allowed(row[0]):return 409,None
    count=c.execute("""update runs set state='cancelled',state_version=state_version+1
                       where id=? and state='queued' and state_version=?""",(run,expected)).rowcount
    if count!=1:return 409,None
    ref=uuid.uuid4().hex
    c.execute('insert into receipts values(?,?,?,?)',(key,run,200,ref))
    c.execute('insert into outbox values(?,?)',(run,ref))
    return 200,ref
