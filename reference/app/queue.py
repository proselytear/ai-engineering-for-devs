"""A claim, its state version and the journal entry commit together."""
from pathlib import Path
import sqlite3

def pick(rows):
    for row in rows:
        if row["state"]=="queued":return row["id"]
    return None

def queue(q,db='var/ci.db'):
    if q["op"]=="pick":return {"id":pick(q["rows"])}
    Path(db).parent.mkdir(exist_ok=True,parents=True)
    con=sqlite3.connect(db,timeout=10)
    con.row_factory=sqlite3.Row
    try:
        with con:
            con.execute("""CREATE TABLE IF NOT EXISTS runs(
                id TEXT PRIMARY KEY,branch TEXT,revision TEXT,state TEXT,
                change_id TEXT NOT NULL DEFAULT '',state_version INTEGER NOT NULL DEFAULT 1)""")
            con.execute("CREATE TABLE IF NOT EXISTS journal(seq INTEGER PRIMARY KEY,run TEXT,action TEXT,t INTEGER)")
            if q["op"]=="list":
                return {"rows":[dict(r) for r in con.execute("SELECT id,branch,change_id AS change,revision,state,state_version FROM runs ORDER BY rowid")]}
            if q["op"]=="events":
                return {"events":[dict(r) for r in con.execute("SELECT * FROM journal ORDER BY seq")]}
            run=q["id"]
            if q["op"]=="put":
                changed=con.execute("""INSERT OR IGNORE INTO runs(id,branch,revision,state,change_id)
                     VALUES(?,?,?,'queued',?)""",(run,q["branch"],q["revision"],q.get("change",run))).rowcount
            elif q["op"] in ("claim","review"):
                old,new=("queued","running") if q["op"]=="claim" else ("running","done")
                changed=con.execute("UPDATE runs SET state=?,state_version=state_version+1 WHERE id=? AND state=?",(new,run,old)).rowcount
            else:return {"error":"bad_operation"}
            if changed:con.execute("INSERT INTO journal(run,action,t) VALUES(?,?,?)",(run,q["op"],q["t"]))
            return {"changed":changed}
    finally:con.close()
