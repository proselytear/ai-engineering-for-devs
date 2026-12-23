import sys,json
from harness.runner import run
print(json.dumps(run(json.load(sys.stdin))))
