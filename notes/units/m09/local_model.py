"""Отдельный добровольный профиль. Только фиксированный локальный адрес Ollama."""
from http.client import HTTPConnection
import json
from pathlib import Path


def chat(messages, tools=None):
    payload = {"model": "qwen3.5:4b", "stream": False, "think": False,
               "messages": messages, "options": {"temperature": 0, "num_predict": 320}}
    if tools:
        payload["tools"] = tools
    wire = json.dumps(payload, ensure_ascii=False)
    print("POST 127.0.0.1:11434/api/chat", wire, flush=True)
    conn = HTTPConnection("127.0.0.1", 11434, timeout=120)
    try:
        conn.request("POST", "/api/chat", wire.encode("utf-8"), {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"Ollama HTTP {response.status}. Проверьте локальную модель")
        result = json.loads(response.read(1_000_000))
    finally:
        conn.close()
    if not result.get("done") or result.get("done_reason") == "length":
        raise ValueError("Неполный ответ модели")
    message = result["message"]
    print("Ответ", json.dumps(message, ensure_ascii=False))
    for key in ("model", "prompt_eval_count", "eval_count", "total_duration"):
        print(key, result.get(key, "?"))
    return message


def session(tool, execute):
    prompt = Path(__file__).with_name("forecast.txt").read_text(encoding="utf-8")
    question = {"role": "user", "content": prompt + "\nЗапроси документ через инструмент до вывода."}
    schema = {"type": "function", "function": {
        "name": tool["name"], "description": tool["description"], "parameters": tool["inputSchema"]}}
    answer = chat([question], [schema])
    calls = answer.get("tool_calls", [])
    if len(calls) != 1:
        raise ValueError("Нужен один tool_call. Вызовов 0. Продолжите с --mcp вручную")
    fn = calls[0]["function"]
    args = fn["arguments"]
    if fn["name"] != "read_spec" or args not in ({"rev": "B1"}, {"rev": "B2"}):
        raise ValueError("Недопустимое предложение. Вызовов 0")
    proposal = {"name": fn["name"], "arguments": args}
    print("Предложение p1", proposal)
    consent = input("Для одного чтения B1 через server.py введите B1. Enter для отказа > ")
    packet = execute(proposal, consent)

    # Составляем второй запрос только из вопроса, проверенного вызова и выдержки.
    assistant = {"role": "assistant", "content": "", "tool_calls": [
        {"type": "function", "function": {"index": 0, **proposal}}]}
    result = {"role": "tool", "tool_name": tool["name"],
              "content": json.dumps(packet, ensure_ascii=False)}
    if input("Передать вопрос, вызов и выдержку той же локальной модели? Введите local > ") != "local":
        print("Отправка остановлена. Второго запроса нет.")
        return
    chat([question, assistant, result])
