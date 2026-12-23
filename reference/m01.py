import json,sys
from app.queue import queue

def measure():
    rows=queue(dict(op='list'))['rows']
    log=queue(dict(op='events'))['events']
    clock=max(r['t'] for r in log)
    periods={}
    for row in rows:
        at={e['action']:e['t'] for e in log if e['run']==row['id']}
        periods[row['id']]=dict(wait=at.get('claim',clock)-at['put'],
                                 work=at['review']-at['claim'] if 'review' in at else None)
    return dict(clock=clock,periods=periods)

if __name__=="__main__":
    q=json.load(sys.stdin)
    print(json.dumps(measure() if q['op']=='measure' else queue(q)))
