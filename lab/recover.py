"""Проверка переносимости собственного учебного проекта без доступа к проверяющему из восстановленной копии."""
from pathlib import Path
import tempfile,json,os,sys,subprocess,hashlib,sqlite3
def rehearsal(project,live):
 from check import git,folder,save,actual
 active,why,recs=actual(project)
 if 23 not in active:raise ValueError('Завершите защиту M23 перед итоговой проверкой переноса.')
 if live!=recs[23]['live']:raise ValueError('Выберите тот же режим, что и при защите.')
 def need(ok,msg):
  if not ok:raise ValueError(msg)
 archive=folder(project)/'restore-test.json'
 report=dict(head=git(project,'rev-parse','HEAD'),attempt=recs[23]['attempt'],live=live,restored=False)
 save(archive,report)
 def call(root,*args):
  env={k:v for k,v in os.environ.items() if k not in ('PYTHONPATH','PYTHONHOME','GIT_DIR','GIT_WORK_TREE','GIT_INDEX_FILE')}
  r=subprocess.run([sys.executable,'-B',*args],cwd=root,text=True,capture_output=True,env=env,timeout=500)
  need(r.returncode==0,'Проверьте '+str(args[0])+' '+str(args[1])+' в восстановленной копии. '+r.stderr[-350:])
  return json.loads(r.stdout)
 flags=['--live'] if live else []
 need(not call(project,'dev.py','status').get('running'),'Сначала остановите свой стенд через dev.py down.')
 need(not git(project,'status','--porcelain'),'Сначала сохраните в Git все исходные изменения и вынесите локальные данные в var.')
 def rows(root):
  with sqlite3.connect((root/'var/ci.db').as_uri()+'?mode=ro',uri=True) as db:return db.execute('select id,state,revision,branch from runs order by id').fetchall()
 before=rows(project)
 with tempfile.TemporaryDirectory(prefix='ci-restore-') as tmp:
  place=Path(tmp).resolve();snap=place/'project.zip';dest=place/'restored'
  call(project,'dev.py','backup',str(snap))
  call(project,'dev.py','restore',str(snap),str(dest))
  need(dest.is_dir() and not dest.is_symlink() and dest.resolve().parent==place,'Нужен собственный каталог восстановления')
  need(git(dest,'rev-parse','HEAD')==report['head'] and before==rows(dest),'Сверьте коммит и очередь')
  need(not any((place/name).exists() for name in ('lab','state')),'Чистый перенос выполняется без материалов курса')
  need(call(dest,'dev.py','doctor')['status']=='ok','Проверьте doctor')
  try:
   call(dest,'dev.py','up',*flags)
   st=call(dest,'dev.py','status',*flags)
   need(st.get('running') and st.get('runs')==len(before),'Восстановленная очередь недоступна')
   report.update(runs=len(before),archive=hashlib.sha256(snap.read_bytes()).hexdigest())
   for key in ('M01','M09','M21'):
    r=subprocess.run([sys.executable,'-B','m12.py'],cwd=dest,text=True,input=json.dumps(dict(op='recall',id=key,live=live)),capture_output=True,timeout=240)
    need(r.returncode==0 and json.loads(r.stdout).get('ok'),'Не извлечено решение '+key)
   report.update(memories=['M01','M09','M21'])
  finally:call(dest,'dev.py','down',*flags)
  need(not call(dest,'dev.py','status')['running'] and before==rows(project),'Проверьте остановку и исходные записи')
 report['restored']=True;save(archive,report)
 return report
