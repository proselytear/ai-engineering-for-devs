"""Внешняя самопроверка в доверенной учебной копии. В рабочий проект не импортируется."""
from pathlib import Path
import argparse, datetime, hashlib, html, importlib, json, os, re, secrets, subprocess, sys
LAB=Path(__file__).resolve().parent
MODES={'live':'подключено','local':'локально','manual':'ручная проверка','replay':'запись','alternative':'учебная замена','missing':'нет подтверждения'}
DEPS=[[],[0],[1],[1,2],[3],[3,4],[1,5],[1,6],[7],[8],[2,3,4,5,6,7,8,9],[2,4,5,6,10],[1,3,5,6,7,8,9,10,11],[5,6,11,12],[2,11],[8,11,12,13],[7,8,9,10,11,12,13,14,15],[1,7,8,9,10,11,12,13,14,15,16],[17],[11,13,14,18],[11,12,13,18,19],[11,12,13,18,19,20],[1,7,14,16,17,19,20,21],list(range(23))]
def label(n):return f'M{n:02}'
def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def enc(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,allow_nan=False,indent=2,default=str)
def save(p,x):
 p.parent.mkdir(parents=True,exist_ok=True)
 tmp=p.with_name(p.name+'.'+secrets.token_hex(4)+'.tmp')
 tmp.write_text(enc(x)+'\n',encoding='utf-8')
 tmp.replace(p)
def digest(b):return hashlib.sha256(b).hexdigest()
def part(n):return 'early' if n<10 else 'middle' if n<17 else 'late'
def checker(n):return importlib.import_module('checks.'+part(n))
def fingerprint(n):
 folder=Path(checker(n).__file__).parent
 files=sorted(p for p in folder.glob(part(n)+'*') if p.suffix in ('.py','.json'))
 return digest(enc({p.name:digest(p.read_bytes()) for p in files}).encode())
def compatible(n,stamp):
 current=fingerprint(n)
 if stamp==current:return True
 # Only the M23 caller changed. Keep prior receipts for the identical M17-M22 checks.
 return (17<=n<23 and stamp=='3e90a81eb7d71db664ff9959f80f9cd6afc467a42cef566ef2e68fef015e6dad'
         and current=='650705090b1e68aced44c2815619fb9e50f573e7c6edca2147849e3f75f57ee3')
def inside(root,name):
 p=(root/name).resolve()
 if p==root or not p.is_relative_to(root):raise ValueError('Ожидался файл внутри '+root.name)
 return p
class Context:
 def __init__(self,project,out,prior,live=False):
  self.project=Path(project).resolve();self.out=Path(out).resolve()
  self.out.mkdir(parents=True,exist_ok=True)
  self.live=bool(live);self.prior=prior;self.reads=[];self.calls=[]
 def need(self,condition,reason):
  if not condition:raise ValueError(reason)
 def run(self,*args,cwd=None,timeout=60,ok=True,input=None,env=None,text=True):
  r=subprocess.run(list(map(str,args)),cwd=cwd or self.project,capture_output=True,text=text,input=input,timeout=timeout,env=env)
  if (r.returncode==0)!=ok:
   detail=(r.stderr or r.stdout)[-780:]
   raise ValueError('Команда '+Path(str(args[0])).name+' завершилась с кодом '+str(r.returncode)+'. '+(detail if text else detail.decode(errors='replace')))
  return r.stdout
 def cli(self,*args,**kw):return self.run(sys.executable,'-B','dev.py',*args,**kw)
 def api(self,n,payload,timeout=300,**kw):
  file=f'm{n:02}.py'
  self.need((self.project/file).is_file(),f'Не найден {file}. Проверьте раздел {label(n)} и текущий каталог.')
  data=dict(live=self.live);data.update(payload)
  raw=self.run(sys.executable,'-B',file,input=enc(data)+'\n',timeout=timeout,**kw)
  try:answer=json.loads(raw)
  except json.JSONDecodeError as e:raise ValueError(f'{file} должен вывести ровно один JSON-объект. Диагностику направляйте в stderr. Строка {e.lineno}.') from e
  self.need(isinstance(answer,dict),f'{file} вернул значение другого типа. Нужен JSON-объект.')
  self.calls.append({'entry':file,'input':digest(enc(data).encode()),'output':digest(enc(answer).encode()),'live':bool(data['live'])})
  return answer
 def save(self,name,data):
  p=inside(self.out,name);save(p,data);return p
 def get(self,n,name):
  self.need(n in self.prior,f'Нет принятой работы {label(n)}. Сначала пройдите её.')
  p=inside(self.prior[n],name)
  self.need(p.is_file(),f'Для {label(n)} отсутствует {name}. Восстановите проект или повторите шаг.')
  self.reads.append(label(n)+'/'+name)
  return read(p)
def git(project,*args):
 r=subprocess.run(['git',*args],cwd=project,text=True,capture_output=True,timeout=20)
 if r.returncode:raise ValueError('Проверьте Git и наличие хотя бы одного коммита. '+r.stderr[-200:])
 return r.stdout.strip()
def folder(project):
 if Path(git(project,'rev-parse','--show-toplevel')).resolve()!=project:raise ValueError('Откройте корень своего учебного репозитория.')
 root=git(project,'rev-list','--max-parents=0','HEAD').splitlines()[0]
 return project.parent/'state'/('v15-'+root[:16])
def filehashes(path,items):
 vals={}
 for name in sorted(items):
  x=inside(path,name)
  if not x.exists():raise ValueError('Отсутствует '+name)
  files=[x] if x.is_file() else sorted(x.rglob('*'))
  for p in files:
   if not p.is_file():continue
   rel=p.relative_to(path)
   if any(q in ('.git','.env','var','__pycache__','.venv','.DS_Store') for q in rel.parts):continue
   if p.is_symlink():raise ValueError('Для контроля укажите исходный файл вместо ссылки '+str(rel))
   vals[str(rel)]=digest(p.read_bytes())
 return vals
def inputs(project,n):
 wanted=list(checker(n).INPUTS[n])
 if n==23 and (project/'delivery/change.json').is_file():
  kind=read(project/'delivery/change.json')['type']
  if kind not in ('pause','own'):raise ValueError('Укажите тип задачи из M22.')
  wanted+=['specs/002-'+kind]
  if kind=='pause':wanted+=['pause_guard.py']
 manifest=project/'manifest.json'
 if manifest.exists():
  extra=read(manifest).get(label(n),[])
  if not isinstance(extra,list) or not all(isinstance(s,str) for s in extra):raise ValueError('manifest.json должен содержать списки имён по номерам Mxx.')
  wanted.extend(extra)
 return filehashes(project,set(wanted))
def dependency(r):
 # Единственная ранняя расширяемая граница. После повторной проверки
 # совместимый диспетчер сохраняет связи. Подмена кода до проверки видна.
 if r['module']==0 and r['ok']:
  return digest(enc({k:r[k] for k in ('origin','checker','outputs','observed')}).encode())
 return r['attempt']
def actual(project):
 state=folder(project);accepted={};reasons={};records={}
 for n in range(24):
  root=state/label(n)
  try:
   if not (root/'active.json').is_file():reasons[n]='ещё нет попытки';continue
   ptr=read(root/'active.json');r=read(inside(root/'runs',ptr['attempt'])/'receipt.json')
   records[n]=r
   if not r['ok']:reasons[n]='нужна правка. '+r['hint'];continue
   if r['module']!=n or r['origin']!=state.name or ptr['sha']!=digest(enc(r).encode()):raise ValueError('некорректная запись о попытке')
   if not compatible(n,r['checker']):raise ValueError('версия проверяющего изменилась')
   current=inputs(project,n)
   diff=next((k for k in sorted(set(current)|set(r['inputs'])) if current.get(k)!=r['inputs'].get(k)),None)
   if diff:raise ValueError('изменён вход '+diff)
   for i in DEPS[n]:
    if i not in accepted or r['uses'][str(i)]!=dependency(records[i]):raise ValueError('нужна действующая проверка '+label(i))
   p=inside(root/'runs',r['attempt'])
   for f,h in r['outputs'].items():
    dest=inside(p,f)
    if not dest.is_file() or digest(dest.read_bytes())!=h:raise ValueError('изменён результат '+f)
   accepted[n]=p;reasons[n]='принято'
  except (ValueError,TypeError,KeyError,OSError) as exc:reasons[n]=str(exc)
 return accepted,reasons,records
def check(n,project,live=False,debug=False):
 state=folder(project);active,status,records=actual(project)
 for i in DEPS[n]:
  if i not in active:raise ValueError(f'{label(i)}. {status[i]}. Восстановите входы и выполните python3 -B ../lab/check.py {label(i)}'+(' --live' if live else ''))
 if n in (19,20,21,22,23) and records[18]['live']!=live:raise ValueError('Повторите в режиме, в котором получили TEST в M18, либо начните с M18 в новом режиме.')
 token=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+secrets.token_hex(4)
 root=state/label(n)
 out=root/'runs'/token;ctx=Context(project,out,active,live)
 r=dict(module=n,attempt=token,ok=False,live=bool(live),origin=state.name,components={},observed={},hint='',inputs={},outputs={},uses={str(i):dependency(records[i]) for i in DEPS[n]},checker=fingerprint(n),commit=git(project,'rev-parse','HEAD'))
 try:
  r['inputs']=inputs(project,n)
  result=checker(n).verify(n,ctx)
  ctx.need(all(v in MODES for v in result['components'].values()),'Неизвестный тип проверки.')
  ctx.need(inputs(project,n)==r['inputs'],'Входы изменены во время проверки. Сверьте git diff и повторите проверку.')
  r.update(observed=result['observed'],components=result['components'],ok=True)
  r['outputs']={str(p.relative_to(out)):digest(p.read_bytes()) for p in out.rglob('*') if p.is_file() and not p.is_symlink()}
 except Exception as e:
  if debug:raise
  r['hint']=(str(e) or type(e).__name__)[-1200:]
 r['observed_reads']=ctx.reads;r['calls']=ctx.calls
 save(out/'receipt.json',r)
 chosen=r
 if r['ok'] and n<=17 and n in active and all(r[k]==records[n][k] for k in ('inputs','uses','live','components','outputs','checker')):
  chosen=records[n]
 save(root/'last.json',r)
 save(root/'active.json',dict(attempt=chosen['attempt'],sha=digest(enc(chosen).encode())))
 return r
def scope(a,recs):
 needed={2:['Ollama'],3:['Ollama'],4:['Ollama'],5:['BGE'],6:['MCP stdio','CI HTTP'],8:['Spec Kit'],10:['Hermes'],11:['Hermes'],12:['Hindsight'],13:['OPA'],14:['Ollama'],15:['Docker'],16:['Beads','Hermes'],17:['OPA','agent','Hindsight'],19:['Ollama','OPA'],20:['OTLP','OPA','Hindsight'],21:['Hindsight','OPA','agent'],23:['MCP','OPA','OTLP','agent','Hindsight','BGE','Spec Kit']}
 todo=[]
 for n,features in needed.items():
  missing=[x for x in features if n not in a or recs[n]['components'].get(x)!='live']
  if missing:todo.append(label(n)+' · '+', '.join(missing))
 return todo
def report(project):
 state=folder(project);a,why,recs=actual(project)
 titles=read(LAB/'titles.json') if (LAB/'titles.json').exists() else [label(i) for i in range(24)]
 todo=scope(a,recs)
 passed=len(a)==24 and not todo
 products={}
 for n,product,key in [(3,'IDE','ide'),(16,'Orca','orca')]:
  item=recs.get(n,{})
  method=item.get('components',{}).get(product,'missing')
  observation=item.get('observed',{}).get(key,{})
  current=n in a
  if product=='IDE':
   # The optional log may have changed without changing the project's required inputs.
   if current and method=='manual':
    current=checker(3).probes.workplace(Context(project,state,{}))==observation
   if not current:method,observation='missing',{}
  products[product]=dict(method=method,current=current,observation=observation)
 rows=[];body=[]
 for n in range(24):
  item=recs.get(n,{});services=item.get('components',{})
  if n==3 and item:
   services={k:services[k] for k in ('Terminal','Git','Ollama') if k in services}
   services['IDE']=products['IDE']['method']
  attempts=list((state/label(n)/'runs').glob('*/receipt.json'))
  history=sum(read(f).get('ok') is True for f in attempts)
  rows.append(dict(module=label(n),title=titles[n],pastSuccess=history,attempts=len(attempts),status=why[n],attempt=item.get('attempt'),commit=item.get('commit'),components=services))
  css='ok' if n in a else 'wait'
  text=' · '.join(f'{k} ({MODES.get(v,v)})' for k,v in services.items()) or 'Нет измерений'
  from html import escape as esc
  body.append(f'<section class="{css}"><b>{label(n)} &nbsp; {esc(titles[n])}</b><p>{esc(why[n])}</p><small>{esc(text)}</small><p>Успешных попыток за всё время: {history} из {len(attempts)}</p></section>')
 proof=read(state/'restore-test.json') if (state/'restore-test.json').is_file() else {}
 recovered=bool(23 in a and proof.get('restored') and proof.get('attempt')==recs[23]['attempt'] and proof.get('head')==git(project,'rev-parse','HEAD') and recs[23]['live']==proof.get('live'))
 audit=dict(complete=len(a)==24,integrated=passed,required=todo,current=list(a),modules=rows,products=products,restored=recovered,operational=passed and recovered)
 save(state/'report.json',audit)
 result='Проверены все обязательные подключения в проекте' if passed else 'Полная сборка пока не подтверждена'
 lead='<h2>'+result+'</h2><p>'+('Ещё проверить с --live' if todo else '' if passed else 'Все обязательные вызовы подтверждены. Проверьте актуальность оставшихся шагов.')+'</p>'+'<ul>'+''.join('<li>'+esc(line)+'</li>' for line in todo)+'</ul>'
 lead+='<p>Восстановление в новом каталоге · '+('проверено' if recovered else 'нужен restore-test после остановки')+'</p>'
 lead+='<p>Отдельные проверки рабочего места и оркестратора</p><ul>'
 for name,entry in products.items():
  title=name
  if name=='IDE' and entry['method']=='manual':
   obs=entry['observation']
   title+=f" ({obs['product']} {obs['version']})"
  status=MODES[entry['method']] if entry['current'] else 'нет актуальной проверки'
  lead+=f'<li>{esc(title)} · {esc(status)}</li>'
 lead+='</ul>'
 lead+='<p>Эти две отметки относятся только к штатным интерфейсам. Они не влияют на проверку основного маршрута через терминал и Beads. Отчёт показывает уже проведённые испытания. Для проверки запущенного сейчас стенда используйте dev.py status.</p>'
 (state/'report.html').write_text('<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Самопроверка проекта</title><style>body{background:#0e171f;color:#f4f8fc;max-width:860px;margin:2em auto;padding:0 20px;font:18px/1.5 system-ui}section{padding:1em;border-left:3px solid #ffcc77;background:#192834;margin-bottom:12px}.ok{border-color:#44e2bc}small{color:#c4d6e3}p{overflow-wrap:anywhere;margin:.35em 0}</style><h1>Проверено '+str(len(a))+' из 24</h1>'+lead+'<p>Для подтверждения подключения найдите нужный компонент и пометку «подключено». Запись и учебная замена показывают отдельный опыт.</p>'+''.join(body)+'</html>',encoding='utf-8')
 return state/'report.html'
def main():
 ap=argparse.ArgumentParser(description='Личная проверка проекта v15. Выполняйте только в своём доверенном проекте.')
 ap.add_argument('step',help='M00…M23, report, verify или path Mxx');ap.add_argument('num',nargs='?')
 ap.add_argument('--live',action='store_true')
 a=ap.parse_args();p=Path.cwd().resolve()
 if a.step=='restore-test':
  from recover import rehearsal
  print(enc(rehearsal(p,a.live)));print(report(p));return 0
 if a.step in ('report','verify','accept'):
  print(report(p))
  if a.step in ('verify','accept'):
   summary=read(folder(p)/'report.json')
   if not summary['integrated']:
    print('Проверьте все работы и подключения. Требуют запуска с --live:',*summary['required'],sep='\n')
    return 1
   if a.step=='accept' and not summary['operational']:
    print('Остановите службы и выполните restore-test --live.');return 1
   print('Все 24 работы актуальны. Обязательные подключения подтверждены.')
  return 0
 val=a.num if a.step=='path' else a.step
 if not re.fullmatch('M(0[0-9]|1[0-9]|2[0-3])',val or ''):raise ValueError('Укажите номер от M00 до M23 латинской буквой M.')
 n=int(val[1:])
 if a.step=='path':
  r=folder(p)/val/'last.json'
  if not r.is_file():raise ValueError('Сначала запустите проверку '+val)
  print(r.parent/'runs'/read(r)['attempt']);return 0
 r=check(n,p,a.live)
 print(val,'принято' if r['ok'] else 'исправьте входы',r['hint'])
 if r['ok']:print(enc(r['observed'])[:1200])
 print('Компоненты',', '.join(k+' ('+MODES[v]+')' for k,v in r['components'].items()))
 print('Отчёт',report(p));return int(not r['ok'])
if __name__=='__main__':
 try:sys.exit(main())
 except (ValueError,OSError,KeyError,subprocess.SubprocessError) as e:
  print('Проверка остановлена.',e,file=sys.stderr);sys.exit(1)
