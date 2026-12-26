"""Явный профиль. Новый Hindsight без адреса внешнего банка и без томов."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
from threading import Timer

IMAGE = "ghcr.io/vectorize-io/hindsight@sha256:b664c5365079f9c782f89d1bbe765709534c973bf02bd60c8f1fdcca9625aba3"
MODEL = "qwen3.5:4b"


def ollama(path, data):
    client = HTTPConnection("127.0.0.1", 11434, timeout=120)
    try:
        client.request("POST", path, json.dumps(data).encode(), {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Ollama HTTP {response.status}. Проверьте ollama list и модель {MODEL}.")
        return json.loads(response.read())
    finally:
        client.close()


def new_bank(documents):
    endpoint = subprocess.run(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
        text=True, capture_output=True, timeout=10, check=True,
    ).stdout.strip()
    for host in (endpoint, os.getenv("DOCKER_HOST") or endpoint):
        if not host.startswith(("unix:///", "npipe:////./pipe/")):
            raise RuntimeError("Нужен локальный Docker через Unix-сокет или именованный канал")
    ollama("/api/show", {"model": MODEL})
    inner = Path(__file__).with_name("sandbox.py").read_text(encoding="utf-8")
    cmd = ["docker", "run", "--rm", "--pull=never", "--network", "none", "-i",
           "--entrypoint", "python3", IMAGE, "-u", "-c", inner]
    print("Открываю временный Hindsight без сети. Жду готовности API.", flush=True)
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as child:
        timer = Timer(450, child.kill)
        timer.start()
        try:
            def send(payload):
                child.stdin.write(json.dumps(payload) + "\n")
                child.stdin.flush()

            send(documents)
            result = None
            for line in child.stdout:
                event = json.loads(line)
                if "progress" in event:
                    print(event["progress"], flush=True)
                elif "chat" in event:
                    req = event["chat"]
                    text = json.dumps(req, ensure_ascii=False)
                    if "PRIVATE-15" in text or "без учёта регистра" in text:
                        raise RuntimeError("В запросе Reflect обнаружен исключённый фрагмент")
                    req.update(model=MODEL, stream=False, temperature=0, reasoning_effort="none")
                    send(ollama("/v1/chat/completions", req))
                elif "result" in event:
                    result = event["result"]
            if child.wait(timeout=10) != 0 or not result:
                raise RuntimeError("Новый банк не завершил опыт. Проверьте образ, Docker и ресурсы.")
            return result
        finally:
            timer.cancel()
            if child.poll() is None:
                child.kill()
