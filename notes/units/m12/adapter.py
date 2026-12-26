"""Hook политики М12. При импорте ничего не запускает."""
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4

HERE = Path(__file__).resolve().parent
REFERENCE = HERE / "policy.rego"
OPA = "openpolicyagent/opa:1.23.2-static"
QUERY = "data.notes.allow"
MARK = "[локально]"


def container(image, mounts, args, data=b""):
    """Короткий локальный запуск. Не скачиваем образы, не публикуем порты."""
    endpoint = os.environ.get("DOCKER_HOST")
    if not endpoint or os.environ.get("DOCKER_CONTEXT"):
        endpoint = subprocess.run(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
            capture_output=True, check=True, timeout=5,
        ).stdout.decode().strip()
    if not endpoint.startswith(("unix://", "npipe://")):
        raise ValueError("Для опыта нужен локальный Docker.")
    name = "notes-m12-" + uuid4().hex
    cmd = ["docker", "run", "--rm", "--name", name, "--pull=never",
           "--network=none", "--read-only", "--cap-drop=ALL",
           "--security-opt=no-new-privileges", "--user", "65534:65534",
           "--memory=192m", "--pids-limit=64", "-i"]
    for path, target in mounts:
        if path.is_symlink() or not path.is_file() or "," in str(path):
            raise ValueError("Проверьте обычный файл и путь без запятых.")
        cmd.extend(["--mount", f"type=bind,src={path.resolve()},dst={target},readonly"])
    try:
        return subprocess.run(cmd + [image, *args], input=data, capture_output=True,
                              timeout=20, check=True).stdout
    except subprocess.TimeoutExpired:
        # Не оставляем именно свой контейнер при обрыве связи с клиентом.
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=5)
        raise


def facts(req, read_open=True):
    """Текст проверяет локальный адаптер. В OPA идёт лишь результат проверки."""
    action = req["action"]
    text = req["text"]
    if action not in ("read", "send") or not isinstance(text, str):
        raise ValueError("Неизвестная операция или формат текста")
    if action == "send" and not text.strip():
        raise ValueError("Пустой запрос")
    result = {k: req[k] for k in ("action", "feature_trace_id", "spec_rev", "recipient")}
    if not all(isinstance(v, str) and v for v in result.values()):
        raise ValueError("Не заполнены параметры операции")
    result["read_open"] = read_open is True
    result["marked"] = MARK in text
    return result


def verdict(reply):
    """Разобрать JSON команды opa eval для одного выражения, не HTTP Data API."""
    if not isinstance(reply, dict) or reply.get("errors"):
        return "error"
    if "result" not in reply or reply["result"] == []:
        return "undefined"
    rows = reply["result"]
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return "invalid"
    exprs = rows[0].get("expressions")
    if not isinstance(exprs, list) or len(exprs) != 1 or not isinstance(exprs[0], dict):
        return "invalid"
    value = exprs[0].get("value")
    if type(value) is not bool:
        return "invalid"
    return "allow" if value else "deny"


def evaluate(data, *, rules=REFERENCE, query=QUERY):
    """Запрос OPA по выделенным признакам. Процессу не нужен сам документ."""
    try:
        raw = container(OPA, [(rules, "/unit/policy.rego")],
                        ["eval", "--format=json", "--stdin-input",
                         "--data", "/unit/policy.rego", query], json.dumps(data).encode())
        return verdict(json.loads(raw))
    except subprocess.TimeoutExpired:
        return "timeout"
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return "error"


def decide(req, *, rules=REFERENCE, read_open=True, query=QUERY):
    """У отсутствующего решения, неверного типа и сбоя разные причины остановки."""
    try:
        data = facts(req, read_open)
    except (ValueError, KeyError, TypeError):
        return "error"
    return evaluate(data, rules=rules, query=query)


def policy(req: dict) -> bool:
    """Публичный профиль Hooks(policy=policy), с реальным OPA."""
    return decide(req) == "allow"
