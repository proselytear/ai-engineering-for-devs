"""Клиент одного локального сервера. Выбор разрешённой редакции остаётся у хоста."""
import json
import os
from pathlib import Path
import subprocess
import sys

SERVER = Path(__file__).resolve().with_name("server.py")
META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientCapabilities": {},
    "io.modelcontextprotocol/clientInfo": {"name": "notes-reader", "version": "1.0"},
}


def rpc(number, method, *, trace=False, **params):
    # В этой редакции каждый запрос самодостаточен. Новый процесс на каждый обмен.
    request = {"jsonrpc": "2.0", "id": number, "method": method,
               "params": {"_meta": META, **params}}
    wire = json.dumps(request, ensure_ascii=False) + "\n"
    if trace:
        print("stdin ", wire, end="", flush=True)
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-S", str(SERVER)], input=wire.encode("utf-8"),
            capture_output=True, timeout=5, cwd=SERVER.parent, env=env, check=True,
        )
    except subprocess.SubprocessError as exc:
        raise RuntimeError("Обмен с server.py прерван. Автоповтора нет") from exc
    line = proc.stdout.decode("utf-8")
    if trace:
        print("stdout", line, end="")
    if not line.endswith("\n") or line.count("\n") != 1:
        raise ValueError("Ожидался один ответ JSON-RPC")
    reply = json.loads(line)
    if (reply.get("jsonrpc") != "2.0" or type(reply.get("id")) is not int
            or reply["id"] != number):
        raise ValueError("Ответ не соответствует запросу MCP")
    if "error" in reply:
        raise ValueError(f"Ошибка RPC {reply['error']['code']}")
    if reply["result"].get("resultType") != "complete":
        raise ValueError("Запрос не завершён")
    return reply["result"]


def describe(trace=False):
    tools = rpc(1, "tools/list", trace=trace)["tools"]
    if len(tools) != 1 or tools[0]["name"] != "read_spec":
        raise ValueError("Не найден единственный ожидаемый инструмент read_spec")
    return tools[0]


def fetch(rev, trace=False):
    if rev not in ("B1", "B2"):
        raise ValueError("Нужна редакция B1 или B2")
    result = rpc(2, "tools/call", trace=trace, name="read_spec", arguments={"rev": rev})
    if result.get("isError") is not False:
        raise ValueError("Ошибка read_spec. Проверьте аргумент, путь и заголовок документа")
    block, = result["content"]
    if block["type"] != "text":
        raise ValueError("Нужен текстовый блок")
    doc = json.loads(block["text"])
    if (set(doc) != {"rev", "source", "text"} or doc["rev"] != rev
            or doc["source"] != f"harness/specs/{rev}.md"
            or not doc["text"].startswith(f"# {rev}. ")):
        raise ValueError("Ответ расходится с запросом редакции")
    return doc


def read(rev: str) -> str:
    """Для Hooks(read=read). Возвращает исходный UTF-8 текст, включая конец строки."""
    return fetch(rev)["text"]
