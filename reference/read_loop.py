"""One loop for the local model and later adapters. Model output never becomes a command."""
import hashlib
import json
import re
import secrets
from m02 import ask

def cycle(job,choose,execute,config=None):
    cfg={'steps':4,'tools':2,'allow':['list','read'],**(config or {})}
    log=[]
    calls=0
    run,revision=job.get('id'),job.get('revision')
    ids=state=None
    def stop(reason):
        return dict(stop=reason,trace=log,calls=calls,state=state,steps=len(log),
                    attempts=sum(r['action'] in ('list','read') for r in log))
    def identifier(value):
        return isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9._-]{1,60}',value)
    if run is None and revision is None:return stop('clarify')
    if not identifier(run if run is not None else revision):return stop('denied')
    for _ in range(min(cfg['steps'],job.get('limit',cfg['steps']))):
        expected='finish' if state else 'read' if run else 'list' if ids is None else 'clarify'
        options=['finish','clarify'] if expected in ('finish','clarify') else ['list','read']
        observation=dict(id=run,revision=revision,state=state,possible_ids=ids)
        proposal,evidence=choose(options,observation)
        row=dict(evidence,executed=False)
        log.append(row)
        if isinstance(proposal,dict):
            action=proposal.get('action')
            row.update(action=action)
            if set(proposal)!={'action','argument'} or proposal['argument']!=(run if action=='read' else revision):
                return stop('denied')
        else:
            action=proposal
            row.update(action=action)
        if len(log)>1 and action in ('read','list') and action==log[-2]['action']:return stop('stalled')
        if action!=expected:return stop('denied')
        if action in ('finish','clarify'):return stop(action)
        argument=run if action=='read' else revision
        if not identifier(argument) or action not in cfg['allow']:return stop('denied')
        if calls>=min(2,cfg['tools']):return stop('budget')
        result=execute(action,argument)
        if result.get('error')=='denied':return stop('denied')
        calls+=1
        row.update(result,executed=True)
        if result.get('error'):return stop(result['error'])
        if action=='list':
            ids=result['ids']
            if len(ids)==1:run=ids[0]
        else:
            if result.get('id')!=run or not result.get('state'):return stop('clarify')
            state=result['state']
            revision=result['revision']
    return stop('budget')

def inspect_queue(q,execute,context='',sources=()):
    live=bool(q.get('live'))
    attempt=secrets.token_hex(10)
    script=iter(q.get('script',[]) if not live else [])
    def choose(options,obs):
        known=obs['id'] is not None
        if options[0]=='finish':
            instruction=(
                'Return "finish" if the observation contains both id and state. '
                'Return "clarify" when multiple possible IDs remain or the list is empty.\n'
                'Observation: {"possible_ids":["a","b"]}\nDecision: "clarify"\n'
                'Observation: {"id":"z","state":"done"}\nDecision: "finish"\n')
            visible={'id':obs['id'],'state':obs['state']} if known else {'possible_ids':obs['possible_ids']}
        else:
            instruction=(
                'Return "read" to get a build by its exact id. Return "list" to find ids by revision.\n'
                'Observation: {"revision":"abc"}\nDecision: "list"\n'
                'Observation: {"id":"x"}\nDecision: "read"\n')
            visible={'id':obs['id']} if known else {'revision':obs['revision']}
        prompt=(context+'\nChoose one CI action for the LAST observation.\n'+instruction+
                'Observation: '+json.dumps(visible,separators=(',',':'))+'\nDecision: ')
        if not live:
            fallback=options[0 if known else 1] if options[0]=='finish' else options[int(known)]
            return next(script,fallback),{}
        receipt=ask(dict(prompt=prompt,choices=options,live=True))
        if receipt.get('error'):return None,dict(model_error=receipt['error'])
        return receipt['answer'],dict(choices=options,receipt=receipt)
    result=cycle(q,choose,execute,{'tools':q.get('tools',2)})
    if result['trace'] and 'model_error' in result['trace'][-1]:result['stop']='model_error'
    return dict(result,mode='live' if live else 'rules',attempt=attempt,sources=list(sources),
                context=hashlib.sha256(context.encode()).hexdigest())
