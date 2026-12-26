"""Two local revisions and a boundary that records the target received for dispatch."""
import json
from http.client import HTTPConnection
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4


def target(q):
    return "/notes" if q is None else "/notes?" + urlencode({"q": q})


def s1(q):
    return "S1", target(q)


def s2(q):
    return "S2", target(None)


def fixture(notes, path):
    """In-process B1 model for the two fixed queries. No network."""
    params = parse_qs(urlsplit(path).query, keep_blank_values=True)
    if "q" not in params:
        return 200, notes
    if not params["q"][0]:
        return 400, []
    return 200, [note for note in notes if params["q"][0] in note["title"]]


def http_get(path, port):
    client = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        client.request("GET", path)
        reply = client.getresponse()
        if reply.status != 200:
            raise ValueError(f"HTTP {reply.status}. Проверьте копию B и путь запроса.")
        data = reply.read(8193)
        if len(data) > 8192:
            raise ValueError("Слишком большой ответ для двух учебных записей.")
        return reply.status, json.loads(data.decode("utf-8"))
    finally:
        client.close()


class Boundary:
    def __init__(self, case, port=None):
        self.case = case
        self.port = port
        self.origin = {}

    def bind(self, attempt):
        self.origin = {key: attempt[key] for key in ("run_id", "trace_id")}

    def send(self, path, revision):
        # Record at the transport boundary, after the sender has built the target.
        ids = {**self.origin, "span_id": uuid4().hex[:16]}
        wire = {**ids, "path": path, "sender": revision}
        if self.port is None:
            code, rows = fixture(self.case["notes"], path)
        else:
            code, rows = http_get(path, self.port)
        if not isinstance(rows, list) or any(row not in self.case["notes"] for row in rows):
            raise ValueError("Ответ отличается от учебных данных. Проверьте изолированную копию.")
        if path == "/notes" and rows != self.case["notes"]:
            raise ValueError("Нужны ровно две учебные записи в порядке id. Проверьте начальные данные.")
        return {"wire": wire, "reply": {**ids, "status": code, "ids": [note["id"] for note in rows]}}

    def dispatch(self, build, q):
        revision, path = build(q)
        return self.send(path, revision)

    def controls(self):
        # Independent literal request, bypassing both sender revisions.
        plain = self.send("/notes", "direct")
        filtered = self.send("/notes?q=" + self.case["q"], "direct")
        return [filtered, plain]
