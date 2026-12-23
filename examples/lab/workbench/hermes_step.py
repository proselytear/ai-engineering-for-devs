"""Run as a separate clean process using the selected Hermes interpreter."""
import json,sys,os
from pathlib import Path
if len(sys.argv)>1:
    sys.path.insert(0,str(Path(sys.argv[1]).resolve()))
    import hermes_bootstrap
from run_agent import AIAgent
message=json.loads(sys.stdin.readline())
agent=AIAgent(model="qwen3.5:4b",provider="custom",base_url="http://127.0.0.1:11434/v1",
              api_key="local-only",request_overrides={"temperature":0,"response_format":{"type":"json_object"}},max_tokens=900,max_iterations=1,enabled_toolsets=[],
              skip_context_files=True,skip_memory=True,skip_background_review=True,
              save_trajectories=False,quiet_mode=True,platform="cli",cwd=os.getcwd())
if agent.tools:raise SystemExit('Refusing to run with built-in tools enabled')
ans=agent.run_conversation(user_message=message['prompt'],system_message="Only return one valid JSON object. No prose. You have no tools. Only propose the next step.")
text=ans.get('final_response') or ''
try:proposal=json.loads(text.strip().removeprefix('```json').removesuffix('```').strip())
except ValueError:proposal=None
print("RESULT "+json.dumps(dict(proposal=proposal,tools=len(agent.tools or []),success=bool(text) and not ans.get('failed'),length=len(text),failure=bool(ans.get("failed")),error=str(ans.get("error"))[:180] if ans.get("error") else ""),ensure_ascii=False))
