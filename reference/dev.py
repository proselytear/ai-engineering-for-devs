"""Small stable command dispatcher, called from the root of the project."""
import json, sqlite3, subprocess, sys
from pathlib import Path

def require_root():
    result = subprocess.run(
        ['git', 'rev-parse', '--show-toplevel'], capture_output=True, text=True
    )
    if result.returncode or Path(result.stdout.strip()).resolve() != Path.cwd().resolve():
        sys.exit('Примеру нужен собственный Git. Из корня курса запустите python3 -B demo.py.')


def doctor():
    if sys.version_info < (3,11):
        sys.exit('Нужен Python 3.11+')
    from shutil import which
    if not which('git'):sys.exit('Установите Git и повторите git --version')
    require_root()
    Path('var').mkdir(exist_ok=True)
    with sqlite3.connect(':memory:') as db:
        if db.execute('select 1').fetchone()!=(1,):sys.exit('Проверьте SQLite')
    project=Path('project.id').read_text().strip()
    if not project:sys.exit('Заполните project.id')
    print(json.dumps(dict(project=project,status='ok')))

if __name__=='__main__':
    args=sys.argv[1:]
    if args==['doctor']:doctor()
    else:
        script='setup_ci.py' if args[:1]==['replay'] else 'ops.py'
        if not Path(script).is_file():
            sys.exit('Нет обработчика '+script+'. Пока доступна команда doctor.')
        sys.exit(subprocess.call([sys.executable,'-B',script,*args]))
