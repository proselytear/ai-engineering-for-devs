"""Единственное место сетевого вызова. В режиме записи сеть выключена."""
from hashlib import sha256
from http.client import HTTPConnection
import json
from time import perf_counter_ns

MAIN = "qwen3.5:4b"
SPARE = "qwen2.5-coder:7b"
MODELS = (MAIN, SPARE)
SERVER = "127.0.0.1:11434"
WINDOW, OUTPUT = 2048, 192
EXAMPLE = (
    "Дополнительно назови id по порядку для q=java и q=Java. "
    "Даны три заметки (id, title, body): "
    "(1, Java, java), (2, java, x), (3, JavaScript, x)."
)


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def local(path, payload=None):
    connection = HTTPConnection("127.0.0.1", 11434, timeout=120)
    try:
        if payload is None:
            connection.request("GET", path)
        else:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            connection.request("POST", path, body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"{path} вернул HTTP {response.status}")
        return json.loads(response.read(2_000_000))
    finally:
        connection.close()


def catalog(names):
    installed = local("/api/tags")["models"]
    versions = {m["name"]: m["digest"] for m in installed if m["name"] in names}
    if set(names) != versions.keys():
        raise ValueError("Нет локальной модели: " + ", ".join(sorted(set(names) - versions.keys())))
    return versions


class Transport:
    """Обращение к адаптеру, попытка HTTP и ответ сервера различаются."""
    reviewed = False

    def __init__(self, examples, live=()):
        self.examples = examples
        self.live = live
        self.attempts = []
        self.receipts = []
        self.versions = catalog(live) if live else {}

    def send(self, model, text, run_id):
        if model not in MODELS:
            raise ValueError("Вне локального каталога")
        if not self.live:
            example = self.examples[model]
            if example["prompt_sha256"] != digest(text):
                raise ValueError("Вход отличается от записи. Не подставляйте сохранённый ответ.")
            self.attempts.append((run_id, model))
            return example["answer"]

        if model not in self.live:
            raise ValueError("Сеть для этой модели выключена")
        options = dict(temperature=0, num_ctx=WINDOW, num_predict=OUTPUT)
        payload = dict(model=model, stream=False, options=options,
                       messages=[dict(role="user", content=text)])
        if model == MAIN:
            payload["think"] = False
        self.attempts.append((run_id, model))
        print(f"Попытка HTTP POST {SERVER}/api/chat {run_id} {model}", flush=True)
        started = perf_counter_ns()
        data = local("/api/chat", payload)
        elapsed = (perf_counter_ns() - started) // 1_000_000
        if data.get("model") != model or data.get("done") is not True:
            raise ValueError("Нет подтверждения выбранной модели и завершения")
        answer = data["message"]["content"]
        sample = dict(run_id=run_id, requested=model, reported=data["model"],
                      server=SERVER, catalog_digest=self.versions[model],
                      prompt_sha256=digest(text), client_ms=elapsed,
                      prompt_tokens=data.get("prompt_eval_count"), output_tokens=data.get("eval_count"),
                      done_reason=data.get("done_reason"), answer=answer)
        for key in ("total_duration", "load_duration", "prompt_eval_duration", "eval_duration"):
            if key in data:
                sample[key + "_ms"] = round(data[key] / 1_000_000, 2)
        self.receipts.append(sample)
        print(f"Ответ HTTP 200 {model}, {elapsed} мс, {sample['done_reason']}", flush=True)
        return answer
