"""Оба локальных клиента включаются только явными параметрами."""
from http.client import HTTPConnection
import json
from urllib.parse import urlencode


def exchange(port, path, body=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=120 if body else 4)
    try:
        if body is None:
            connection.request("GET", path)
        else:
            connection.request("POST", path, json.dumps(body).encode("utf-8"),
                               {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"{port}: HTTP {response.status}")
        return json.loads(response.read(65536))
    finally:
        connection.close()


def direct(notes, q=None):
    """Только чтение. В ответе допускаются только известные учебные заметки."""
    path = "/notes" if q is None else "/notes?" + urlencode({"q": q})
    rows = exchange(8080, path)
    if not isinstance(rows, list) or not all(
        isinstance(row, dict) and type(row.get("id")) is int and row in notes
        for row in rows
    ):
        raise ValueError("Нужен изолированный учебный набор из samples.json")
    return [row["id"] for row in rows]


def generate(model, text):
    options = dict(temperature=0, num_ctx=2048, num_predict=192)
    body = dict(model=model, stream=False, format="json", options=options,
                messages=[dict(role="user", content=text)])
    if model == "qwen3.5:4b":
        body["think"] = False
    data = exchange(11434, "/api/chat", body)
    if data.get("model") != model or data.get("done") is not True:
        raise ValueError("Сервер не подтвердил модель или завершение")
    return data["message"]["content"], dict(
        reported_model=data["model"], in_tokens=data.get("prompt_eval_count"),
        out_tokens=data.get("eval_count"))
