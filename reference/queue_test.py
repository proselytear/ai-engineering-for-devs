from app.queue import pick,queue
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from tempfile import TemporaryDirectory
from pathlib import Path
from copy import deepcopy
assert pick([]) is None
q=[dict(id="r",state="running"),dict(id="b",state="queued"),dict(id="a",state="queued")]
before=deepcopy(q)
for _ in range(2):
    assert pick(q)=="b" and q==before
with TemporaryDirectory() as d:
    path=Path(d)/'copy.db'
    cmd=dict(op="put",id="sample",branch="feature",revision="r1",t=1)
    assert [queue(cmd,path)["changed"] for _ in range(2)]==[1,0]
    barrier=Barrier(2,timeout=5)
    def contender(_):
        barrier.wait()
        return queue(dict(op="claim",id="sample",t=3),path)["changed"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=pool.map(contender,range(2))
    assert sorted(results)==[0,1]
    assert [e["action"] for e in queue(dict(op="events"),path)["events"]]==["put","claim"]
    assert queue(dict(op="list"),path)["rows"][0]["state_version"]==2
    assert queue(dict(op="review",id="sample",t=4),path)["changed"]==1
    assert queue(dict(op="list"),path)["rows"][0]["state_version"]==3
