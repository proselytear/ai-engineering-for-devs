import json, subprocess, sys
from pathlib import Path
v=json.loads(subprocess.check_output([sys.executable,'-B','dev.py','doctor']))
assert v['project']==Path('project.id').read_text().strip()
assert Path('var').is_dir() and v['status']=='ok'
print('ok')
