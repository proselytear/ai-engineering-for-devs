"""Temporary Hermes process. Only localhost and an ephemeral local model relay."""
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading
import time
import sys


def single():
    if len(sys.argv) > 1:
        sys.path.insert(0,sys.argv[1])
        import hermes_bootstrap
    from run_agent import AIAgent
    data = json.loads(sys.stdin.readline())
    agent = AIAgent(model="qwen3.5:4b", provider="custom",
            base_url="http://127.0.0.1:" + str(data["port"]) + "/v1",
            api_key=data["key"], request_overrides={"temperature":0, "response_format":{"type":"json_object"}},
            max_tokens=300, max_iterations=1, enabled_toolsets=[], skip_context_files=True,
            skip_memory=True, skip_background_review=True, save_trajectories=False, quiet_mode=True,
            platform="cli", cwd=os.getcwd())
    if agent.tools:
        raise SystemExit("Tools must be disabled")
    response = agent.run_conversation(user_message=data["prompt"],
                                   system_message="Return a single JSON object only. No prose. No tools.")
    answer = response.get("final_response") or ""
    try:
        proposal = json.loads(answer.strip().removeprefix('''```json''').removesuffix('''```''').strip())
    except ValueError:
        proposal = None
    print("RESULT " + json.dumps(dict(proposal=proposal, tools=0,
                                      success=bool(answer) and not response.get("failed"))))


def chat(messages, actions, *, model="qwen3.5:4b", bundle=False):
    contexts={"qwen3.5:4b":8192,"qwen2.5-coder:7b":4096}
    if model not in contexts:
        raise ValueError("Недопустимый локальный профиль")
    conn = http.client.HTTPConnection("127.0.0.1",11434,timeout=100)
    fields=['body','test'] if bundle else ['body']
    payload = dict(model=model, messages=messages, stream=False, think=False,
                   format={"type":"object","properties":{"action":{"type":"string","enum":actions}},
                           "required":["action"],"additionalProperties":False} if actions else
                          {"type":"object","properties":{k:{"type":"string"} for k in fields},
                           "required":fields,"additionalProperties":False},
                   options=dict(num_ctx=contexts[model], num_predict=240, temperature=0, seed=30))
    try:
        conn.request("POST","/api/chat",json.dumps(payload),{"Content-Type":"application/json"})
        r = conn.getresponse()
        if r.status != 200:
            raise RuntimeError("Ollama не ответил")
        reply = json.load(r)
        if not reply.get("done"):
            raise RuntimeError("Неполный ответ модели")
        return reply
    finally:
        conn.close()


def hermes(python, source, prompt, actions=None, *, bundle=False):
    prompt = prompt.strip()
    key = secrets.token_hex(18)
    exchanges = []
    receipt = {}
    rejected = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            if (self.path != "/v1/chat/completions" or self.headers.get("Authorization") != "Bearer " + key
                    or exchanges):
                rejected.append("повторный запрос" if exchanges else "маршрут либо ключ")
                return self.send_error(403)
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))))
            if not any(prompt in str(m.get("content")) for m in req.get("messages",[])):
                rejected.append("иной текст запроса")
                return self.send_error(403)
            exchanges.append(True)
            try:
                # Allow-list the task only. The client may prepend platform prompts that
                # change the schema. No profile, machine context or instructions travel onward.
                relay=[{"role":"system","content":'Return ONLY JSON {"action":"one_allowed_value"}. '
                      'Use only one literal value from the list: '+json.dumps(actions)
                        if actions else 'Return ONLY JSON with fields body (Python client) and test (Python test file). Encode newlines. No Markdown.' if bundle else 'You write Python for a CI tutorial. Return ONLY JSON containing one string field body with complete Python source. Encode newlines as backslash n. No Markdown.'},
                      {"role":"user","content":prompt}]
                reply = chat(relay, actions, bundle=bundle)
            except (OSError,ValueError,RuntimeError,KeyError) as exc:
                rejected.append("Ollama "+type(exc).__name__)
                return self.send_error(503)
            content = reply["message"]["content"]
            usage = dict(prompt_tokens=reply["prompt_eval_count"], completion_tokens=reply["eval_count"],
                         total_tokens=reply["prompt_eval_count"] + reply["eval_count"])
            receipt.update(model=reply['model'],usage=usage,body=content,at=reply.get('created_at'),ns=reply.get('total_duration'))
            frame = dict(id="chatcmpl-student", model="qwen3.5:4b", created=int(time.time()))
            if req.get("stream"):
                kind = "text/event-stream"
                data = ""
                for delta, reason in [({"role":"assistant","content":content},None),({},"stop")]:
                    frame.update(object="chat.completion.chunk",choices=[dict(index=0,delta=delta,finish_reason=reason)])
                    if reason: frame["usage"] = usage
                    data += "data: " + json.dumps(frame) + "\n\n"
                body = (data + "data: [DONE]\n\n").encode()
            else:
                kind = "application/json"
                frame.update(object="chat.completion",usage=usage,choices=[dict(
                    index=0, message={"role":"assistant","content":content}, finish_reason="stop")])
                body = json.dumps(frame).encode()
            self.send_response(200)
            self.send_header("Content-Type",kind)
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    with tempfile.TemporaryDirectory() as work, HTTPServer(("127.0.0.1",0),Handler) as server:
        thread = threading.Thread(target=server.serve_forever,args=(.05,),daemon=True)
        thread.start()
        env = dict(HERMES_HOME=work+"/.hermes", HOME=work, PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
                   HF_HUB_OFFLINE="1", HERMES_NO_TELEMETRY="1", NO_PROXY="localhost,127.0.0.1",
                   LANG="en_US.UTF-8", HTTP_PROXY="http://127.0.0.1:1",
                   HTTPS_PROXY="http://127.0.0.1:1", UV_OFFLINE="1")
        if path := os.getenv("HERMES_INSTALL_STATE_DIR"):
            env["HERMES_INSTALL_STATE_DIR"] = str(Path(path).resolve())
        args = [str(Path(python).absolute()), "-IB", str(Path(__file__).resolve())]
        if source: args.append(str(Path(source).resolve()))
        home = Path(work)/".hermes"
        home.mkdir()
        (home/"config.yaml").write_text("model:\n  ollama_num_ctx: 65536\n")
        try:
            p = subprocess.run(args,cwd=work,input=json.dumps(dict(prompt=prompt, key=key,port=server.server_port))+"\n",
                               env=env,capture_output=True,text=True,timeout=135)
            if rejected and (p.returncode or not exchanges):
                raise ValueError("Шлюз Hermes остановил опыт. Причина отказа: " + rejected[0])
            if p.returncode or not exchanges:
                phase="после запроса" if exchanges else "до запроса в локальный шлюз"
                raise ValueError(f"Hermes завершился {phase}, код {p.returncode}. Проверьте окружение и наличие модели")
            result=json.loads(next(l[7:] for l in p.stdout.splitlines() if l.startswith("RESULT ")))
            if not receipt or json.loads(receipt['body'])!=result['proposal']:
                raise ValueError('Ответ Hermes отличается от ответа локальной модели')
            return dict(result,receipt=receipt)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    single()
