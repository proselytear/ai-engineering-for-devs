from collections import deque
import json,sys
def key(e):
    return (e['branch'],e['change'])
def candidates(rows):
    current={key(r):r['revision'] for r in rows}
    return [r for r in rows if r['state']=='queued' and current[key(r)]!=r['revision']]

def run(events,until,pilot):
    todo=deque()
    timeline=[]
    free=0
    def serve(instant):
        nonlocal free
        while todo and free<=instant:
            row=todo.popleft()
            begin=max(free,row['at'])
            if begin>instant:
                todo.appendleft(row)
                return
            free=begin+row['work']
            timeline.append(dict(id=row['id'],start=begin,end=free))
    for e in events:
        serve(e['at'])
        if pilot:
            waiting=[dict(row,state='queued') for row in [*todo,e]]
            obsolete={row['id'] for row in candidates(waiting)}
            for prev in list(todo):
                if prev['id'] in obsolete:
                    timeline.append(dict(id=prev['id'],cancelled=e['at']))
                    todo.remove(prev)
        todo.append(e)
        serve(e['at'])
    serve(float('inf'))
    last={key(row):row['revision'] for row in events}
    finish={x['id']:x['end'] for x in timeline if 'end' in x}
    wins=0
    for k,r in last.items():
        current=[e for e in events if key(e)==k and e['revision']==r]
        cutoff=current[0]['at']+3600
        if cutoff>until:return None,timeline
        wins+=min(finish.get(x['id'],float('inf')) for x in current)<=cutoff
    return (100*wins/len(last) if last else None), timeline
def compare(q):
    if q.get('op')=='candidates':return dict(candidates=candidates(q['rows']))
    seen=set()
    events=[]
    for row in sorted(q['events'],key=lambda x:x['at']):
        if row['id'] not in seen:
            events.append(row);seen.add(row['id'])
    b,left=run(events,q['until'],False)
    p,right=run(events,q['until'],True)
    # Последнее поступление задаёт актуальную версию. Начатый запуск нельзя отменить.
    last={key(row):row['revision'] for row in events}
    started={r["id"] for r in right if "start" in r}
    cancelled={r["id"] for r in right if "cancelled" in r}
    missing=any(not any(row["id"] in started for row in events if key(row)==k and row["revision"]==v)
                for k,v in last.items())
    blocked=bool(q.get("guard_failed") or started & cancelled or missing)
    return dict(baseline=b,pilot=p,timeline=dict(baseline=left,pilot=right),
                decision='insufficient' if b is None else 'pilot' if not blocked and p-b>=q['threshold'] else 'stop')
if __name__=='__main__':print(json.dumps(compare(json.load(sys.stdin))))
