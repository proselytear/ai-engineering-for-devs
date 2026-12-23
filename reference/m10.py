from harness.agent import agent
import sys,json
print(json.dumps(agent(json.load(sys.stdin))))
