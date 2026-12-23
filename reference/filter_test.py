from m03 import session
all_rows=session(dict(op='list'))['rows']
assert {r['branch'] for r in all_rows}=={'main','fix'}
for b in ['main','fix','no-such-branch']:
 assert session(dict(op='list',branch=b))['rows']==[r for r in all_rows if r['branch']==b]
