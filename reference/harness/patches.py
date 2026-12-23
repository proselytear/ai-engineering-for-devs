"""Принимаем маленькие правки. Ограничения AST нужны только в авторском учебном опыте."""
from pathlib import Path
import ast,hashlib,json,secrets,time
from .agent import offer
from m13 import TARGETS,revision
TASKS={
'author':'Write exactly one function def request(build, key) that returns a Python dict literal mapping string keys build and key to the two unchanged input parameters. No imports.',
'tester':"""Write four lines of Python. First line: from client.request import request
Then three plain assert statements, checking the complete dictionary. Use this example shape:
assert request('X', 'retry') == {'build': 'X', 'key': 'retry'}
Write the first assertion twice exactly, same build and key, to retry a lost reply. Write a third assertion for the same build with a new key 'fresh'. No other lines.""",
'handler':"""Implement def allowed(state): using a single return of a Boolean comparison. For string parameter state, return True if equal to 'queued', otherwise False. No if statements or imports.""",
'pause':"""Implement def allowed(state, paused): with a single return of a Boolean expression. True only when the string parameter state equals 'queued' AND the paused Boolean is False. No if statements or imports."""
}
REPLAY={
'handler':"def allowed(state):\n    return state == 'queued'\n",
'pause':"def allowed(state,paused):\n    return state == 'queued' and not paused\n"
}

def valid(role,body):
    if not isinstance(body,str) or len(body)>1800:return False
    try:
        tree=ast.parse(body)
        if role=='tester':
            first,*tests=tree.body
            if ast.unparse(first)!='from client.request import request' or len(tests)!=3:return False
            probes=[]
            for row in tests:
                if not isinstance(row,ast.Assert) or row.msg is not None:return False
                t=row.test
                if len(t.ops)!=1 or not isinstance(t.ops[0],ast.Eq):return False
                call=t.left
                if not isinstance(call.func,ast.Name) or call.func.id!='request' or call.keywords:return False
                if not all(isinstance(a,ast.Constant) and type(a.value) is str and a.value for a in call.args):return False
                build,key=[a.value for a in call.args]
                if ast.literal_eval(t.comparators[0])!={'build':build,'key':key}:return False
                probes.append((build,key))
            return probes[0]==probes[1] and probes[2][1]!=probes[0][1]
        if any(not isinstance(node,(ast.Module,ast.FunctionDef,ast.arguments,ast.arg,ast.Return,ast.Dict,
                                    ast.Name,ast.Load,ast.Constant,ast.Compare,ast.Eq,ast.Is,ast.UnaryOp,
                                    ast.Not,ast.BoolOp,ast.And)) for node in ast.walk(tree)):return False
        fn,=tree.body
        args=['build','key'] if role=='author' else ['state','paused'] if role=='pause' else ['state']
        if fn.name!=('request' if role=='author' else 'allowed') or fn.decorator_list or fn.returns or getattr(fn,'type_params',[]):return False
        if [a.arg for a in fn.args.args]!=args or any(a.annotation for a in fn.args.args):return False
        if fn.args.vararg or fn.args.kwarg or fn.args.posonlyargs or fn.args.kwonlyargs or fn.args.defaults:return False
        ret,=fn.body
        if not isinstance(ret,ast.Return):return False
        if role=='author':
            return isinstance(ret.value,ast.Dict) and len(ret.value.keys)==2 and all(
                isinstance(k,ast.Constant) and isinstance(v,ast.Name) and k.value==v.id for k,v in zip(ret.value.keys,ret.value.values)
            ) and {v.id for v in ret.value.values}==set(args)
        def value(node,values):
            if isinstance(node,ast.Constant):return node.value
            if isinstance(node,ast.Name):return values[node.id]
            if isinstance(node,ast.UnaryOp):return not value(node.operand,values)
            if isinstance(node,ast.BoolOp):return all(value(n,values) for n in node.values)
            if isinstance(node,ast.Compare) and len(node.ops)==1:
                a=value(node.left,values)
                b=value(node.comparators[0],values)
                if isinstance(node.ops[0],ast.Is) and type(b) is not bool:raise ValueError()
                return a==b
            raise ValueError()
        for state in ('queued','running','done','cancelled','invalid'):
            for paused in [True,False] if role=='pause' else [False]:
                values={'state':state}
                if role=='pause':values['paused']=paused
                if value(ret.value,values) is not (state=='queued' and not paused):return False
        return True
    except (ValueError,TypeError,SyntaxError,KeyError,AttributeError,RecursionError):return False

def draft(job,cfg,instructions):
    start=time.monotonic()
    role=job['role']
    live=job['live']
    bundle=role=='single'
    task=(TASKS['author']+'\n'+TASKS['tester']) if bundle else TASKS[role]
    filename='both files' if bundle else TARGETS[role]
    attempt=secrets.token_hex(12)
    version=lambda s:hashlib.sha256(s.encode()).hexdigest()
    context='\n'.join([instructions,job['contract'][:600],job['adr'][:400]])
    prompt=(context+'\nTask '+job['task']+' / '+attempt+' / '+filename+'\n'+task+
            (' Return JSON fields body and test with complete Python sources.' if bundle else ' Return JSON with field body, no Markdown or explanation.'))
    records=[]
    cap=job.get('max_calls',min(cfg['steps'],3))
    ok=False
    for i in range(cap):
        tick=time.monotonic()
        text=prompt if not i else 'Try again. Keep the required number of assertions and parameter names. '+prompt
        if not live:
            proposal=job.get('fixture',dict(body=REPLAY.get(role)))
            raw=dict(proposal=proposal,receipt={})
        else:
            try:raw=offer(text,bundle=bundle)
            except (OSError,ValueError,RuntimeError) as exc:
                raw=dict(proposal={},receipt={},error=type(exc).__name__)
        body=raw['proposal'].get('body')
        test=raw['proposal'].get('test')
        ok=(valid('author',body) and valid('tester',test)) if bundle else valid(role,body)
        row=dict(ok=ok,ms=round(1000*(time.monotonic()-tick),4),prompt=version(text),receipt=raw['receipt'])
        if 'error' in raw:row['error']=raw['error']
        records.append(row)
        with open('var/actions.jsonl','a') as f:f.write(json.dumps(dict(role=role,attempt=attempt,task=job['task'],mode='live' if live else 'replay',**row))+'\n')
        if ok:break
    end=time.monotonic()
    if not ok and role in ('handler','pause'):raise ValueError('Нужна новая правка: '+role+' / '+attempt)
    return dict(role=role,path=filename,body=body,test=test,attempt=attempt,task=job['task'],ok=ok,
                contract=version(job['contract']),context=version(context),mode='live' if live else 'replay',
                model_calls=len(records) if live else 0,model_attempts=records,start=start,finish=end,
                duration_ms=(end-start)*1000,revision=revision(job['base'],filename,body,role))
