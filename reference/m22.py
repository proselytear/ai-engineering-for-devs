import sys,json,math
def compare(d):
    rates={}
    for role,rows in d['costs'].items():
        accepted=sum(x['accepted'] for x in rows)
        rates[role]=sum((x['work']+x['review']+x['wait']+x['repair'])*x['rate']+x['model'] for x in rows)/accepted if accepted else None
    gain=d['pilot']-d['baseline'] if None not in (d['pilot'],d['baseline']) else None
    return dict(per_accepted=rates,comparable=all(rates.get(k)!=None for k in ('manual','one','two')),gain=gain,continue_pilot=bool(gain is not None and gain>=d['threshold'] and not d['violations']))
from pathlib import Path
import subprocess,sqlite3
from m18 import run
from m07 import candidates
def replay(d):
    # Rebuild from the immutable source stream, under a path chosen by the caller.
    dest=Path(d['dest'])
    subprocess.run([sys.executable,'-B','dev.py','replay',d['flow'],str(dest)],check=True,capture_output=True,timeout=25)
    db=dest/'ci.db'
    events=json.loads((dest/'flow.json').read_text())
    unique={r['id']:r for r in sorted(events,key=lambda e:e['at'])}
    rows=list(unique.values())
    until=d.get('until',max(r['at'] for r in rows)+3600)
    with sqlite3.connect(db) as con:
        initial=dict(con.execute('select id,state from runs'))
    if initial!={r['id']:'queued' for r in rows}:raise ValueError('Нужны все входные события с начала')
    plan=d['timeline']
    if sorted(x['id'] for x in plan)!=sorted(initial):raise ValueError('Потерян запуск')
    actions=[]
    for i,step in enumerate(plan):
        key=step['id']
        if 'cancelled' in step:actions.append((step['cancelled'],i,'cancel',key))
        else:
            actions.extend([(step['start'],i,'claim',key),(step['end'],i,'finish',key)])
    planned=initial.copy()
    commands=[];answers=[];finished={}
    for at,i,op,key in sorted(actions,key=lambda a:(a[0],a[1],a[2]=='finish')):
        if at<unique[key]['at']:raise ValueError('Запуск ещё не поступил')
        if op=='cancel':
            available=[dict(r,state=planned[r['id']]) for r in rows if r['at']<=at]
            if key not in {r['id'] for r in candidates(available)}:
                return dict(violations=1,percent=None,window=0,units=len({(r['branch'],r['change']) for r in rows}))
            commands.extend([['cancel',key,'k-'+key],['deliver',key]])
            answers.extend([200,1])
            planned[key]='cancelled'
        else:
            commands.append([op,key])
            answers.append(1)
            planned[key]='running' if op=='claim' else 'done'
            if op=='finish':finished[key]=at
    out=run(17,db=str(db),commands=commands)
    violations=int(out['replies']!=answers)
    with sqlite3.connect(db) as con:
        actual=dict(con.execute('select id,state from runs'))
        effects=sorted(con.execute('select id,kind from effects'))
        receipts=dict(con.execute('select id,ref from receipts where code=200'))
    violations+=int(actual!=planned)
    violations+=int(effects!=sorted((k,'start' if st=='done' else 'notify') for k,st in planned.items()))
    violations+=int(set(receipts)!={k for k,st in planned.items() if st=='cancelled'} or len(set(receipts.values()))!=len(receipts))
    def unit(row):return row['branch'],row['change']
    latest={unit(row):row['revision'] for row in rows}
    wins=window=0
    for change,rev in latest.items():
        launches=[row for row in rows if unit(row)==change and row['revision']==rev]
        cutoff=min(r['at'] for r in launches)+3600
        complete=[r for r in launches if actual[r['id']]=='done' and (r['id'],'start') in effects]
        violations+=int(not complete)
        if cutoff<=until:
            window+=1
            wins+=any(finished.get(r['id'],float('inf'))<=cutoff for r in complete)
    percent=100*wins/len(latest) if window==len(latest) else None
    return dict(percent=percent,violations=violations,window=window,units=len(latest))

def experiment(d):
    x=d['experiment'];rates=d['rates']
    if any(not math.isfinite(v) or v<0 for v in rates.values()):raise ValueError('Тариф должен быть конечным и неотрицательным')
    parts=list(x['reasons'])
    shared=('base','contract','packet','model','budget','seconds')
    if not x['live']:parts.append('Серия с учебными ответами')
    roles=['manual','single','serial']+(['parallel'] if x['slots']==2 else [])
    if x['order']!=roles or x['chosen']!=roles[-1]:parts.append('Уточните порядок опытов и лимит М14')
    if not x['comparable']:parts.append('М16 требует повторного опыта')
    attempts=x['attempts']
    if len(set(r['attempt'] for r in attempts))!=len(attempts):parts.append('Номер попытки использован повторно')
    if not all(x.get(k) for k in shared):parts.append('Отсутствует исходный пакет')
    if {r['variant'] for r in attempts}!=set(roles):parts.append('Не все варианты М16 представлены в журнале')
    prices={};accepted={};totals={}
    for role in ('manual','single','serial','parallel'):
        rows=[r for r in attempts if r['variant']==role]
        if role=='parallel' and not rows:continue
        count=sum(r['accepted'] for r in rows)
        accepted[role]=count
        if not count:parts.append(role+' без принятого результата')
        actual=True
        for row in rows:
            if any(not x.get(k) or row.get(k)!=x[k] for k in shared):
                parts.append(role+' с изменённым входом')
                actual=False
            if row['accepted'] and row['elapsed_ms']>1000*x['seconds']:
                parts.append(role+' вышел за предел времени')
                actual=False
            if row['mode']!=('manual' if role=='manual' else 'live') or row['timing']!='recorded':
                parts.append(role+' требует измерения')
                actual=False
            if any(not math.isfinite(row[k]) or row[k]<0 for k in ('work','wait','review','repair','compute_ms')):
                raise ValueError('Длительность должна быть конечной и неотрицательной')
        seconds=sum(r[k] for r in rows for k in ('work','wait','repair','review'))
        ms=sum(r['compute_ms'] for r in rows)
        totals[role]=seconds*rates['labor_s']+ms*rates['compute_s']/1000 if actual and rows else None
        prices[role]=totals[role]/count if actual and count else None
    return dict(comparable=not parts,reasons=list(dict.fromkeys(parts)),accepted=accepted,total=totals,per_accepted=prices)
def boundary(d):
    a,b=d['first'],d['second']
    if min(a['accepted'],b['accepted'])<=0:return dict(price=None)
    denom=a['reviews']*b['accepted']-b['reviews']*a['accepted']
    if not denom:return dict(price=None)
    value=(b['net']*a['accepted']-a['net']*b['accepted'])/denom
    return dict(price=value if value>=0 else None)
if __name__=='__main__':
    data=json.load(sys.stdin)
    print(json.dumps({'replay':replay,'boundary':boundary,'experiment':experiment}.get(data.get('op'),compare)(data)))
