"""Выполняется только как PID 1 в новом контейнере из live.py."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4


class Relay(BaseHTTPRequestHandler):
    """Единственный выход модели из контейнера идёт по stdin/stdout."""

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        print(json.dumps({"chat": request}), flush=True)
        reply = sys.stdin.buffer.readline()
        if not reply:
            return self.send_error(502)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        try:
            self.wfile.write(reply)
        except BrokenPipeError:
            pass  # Клиент уже прервал ожидание.

    def log_message(self, *args):
        pass


def api(method, path, body=None, timeout=180):
    conn = HTTPConnection("127.0.0.1", 8888, timeout=timeout)
    try:
        conn.request(method, path, None if body is None else json.dumps(body).encode(),
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        data = response.read()
        if not 200 <= response.status < 300:
            raise RuntimeError(f"{path}: HTTP {response.status} {data[:480].decode(errors='replace')}")
        return json.loads(data)
    finally:
        conn.close()


def experiment(documents):
    shared = "/v1/default/banks/m15-shared-" + uuid4().hex
    personal = "/v1/default/banks/m15-personal-" + uuid4().hex

    def retain(bank, ids):
        items = [{"document_id": key, "content": documents[key]} for key in ids]
        reply = api("POST", bank + "/memories", {"items": items, "async": False})
        if not reply.get("success"):
            raise RuntimeError(f"Retain: {reply}")

    def recall(bank, query):
        reply = api("POST", bank + "/memories/recall", {"query": query, "budget": "low"})
        return [{k: row[k] for k in ("id", "document_id", "text")} for row in reply["results"]]

    retain(shared, ["A-pair", "old-case"])
    retain(personal, ["private-style"])
    query = "Как менять одно условие при проверке и учитывать регистр при поиске?"
    before = recall(shared, query)
    private = recall(personal, "Какой формат ответа предпочитаю?")
    old, = [r for r in before if r["document_id"] == "old-case" and r["text"] == documents["old-case"]]
    path = shared + "/memories/" + old["id"]
    api("PATCH", path, {"state": "invalidated", "reason": "Противоречит B1"})
    changed = api("GET", path)
    after = recall(shared, query)
    print(json.dumps({"progress": "Retain, Recall, PATCH, повторный Recall завершены. Запускаю Reflect."}))
    reflection = api("POST", shared + "/reflect", {
        "query": "Найди в фактах проверку POST с title «git» из A. Какой приём она подтверждает? Ответь по-русски одной фразой.",
        "fact_types": ["world", "experience"], "exclude_mental_models": True,
        "include": {"facts": {}}, "budget": "low", "max_tokens": 512,
    })
    support = (reflection.get("based_on") or {}).get("memories") or []
    return dict(before=before, private=private, after=after,
                revoked={"id": changed["id"], "state": changed["state"]},
                reflect=reflection["text"], support=[r["id"] for r in support])


def main():
    if os.getpid() != 1 or not os.path.exists("/.dockerenv"):
        raise SystemExit("Используйте lab.py --live-bank")
    signal.signal(signal.SIGALRM, lambda *_: os._exit(124))
    signal.alarm(420)
    docs = json.loads(sys.stdin.buffer.readline())
    proxy = HTTPServer(("127.0.0.1", 0), Relay)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    env = dict(os.environ, HF_HUB_OFFLINE="1", HINDSIGHT_API_HOST="127.0.0.1",
               HINDSIGHT_API_PORT="8888", HINDSIGHT_API_LLM_PROVIDER="openai",
               HINDSIGHT_API_LLM_BASE_URL=f"http://127.0.0.1:{proxy.server_port}/v1",
               HINDSIGHT_API_LLM_MODEL="qwen3.5:4b", HINDSIGHT_API_LLM_API_KEY="local",
               HINDSIGHT_API_LLM_MAX_RETRIES="1", HINDSIGHT_API_LLM_TIMEOUT="120",
               HINDSIGHT_API_RETAIN_EXTRACTION_MODE="chunks",
               HINDSIGHT_API_ENABLE_OBSERVATIONS="false", HINDSIGHT_API_RERANKER_PROVIDER="rrf")
    with tempfile.TemporaryFile() as logs:
        server = subprocess.Popen(["hindsight-api"], cwd="/app/api", stdin=subprocess.DEVNULL,
                                  stdout=logs, stderr=logs, env=env)
        try:
            for _ in range(120):
                if server.poll() is not None:
                    raise RuntimeError("Hindsight завершился при старте")
                try:
                    api("GET", "/health", timeout=2)
                    break
                except (OSError, RuntimeError):
                    time.sleep(1)
            else:
                raise RuntimeError("Нет ответа /health")
            print(json.dumps({"result": experiment(docs)}))
        except Exception:
            logs.seek(max(0, logs.tell() - 1750))
            print(logs.read().decode(errors="replace"), file=sys.stderr)
            raise
        finally:
            server.terminate()


if __name__ == "__main__":
    main()
