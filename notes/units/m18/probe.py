"""Проверки на собственной запущенной копии Notes. Изменения только с --seed."""
import argparse
from http.client import HTTPConnection, HTTPException
import json
import sys


ROWS = [dict(id=i, title=title, body=body) for i, (title, body) in enumerate(
    [("Java", "java"), ("my  java", ""), ("CLI", "java"), ("javascript", "")], 1)]


class Sender(HTTPConnection):
    """Фиксируем отправленную строку HTTP без заголовков и тела."""
    def send(self, data):
        super().send(data)
        if isinstance(data, bytes) and data.startswith((b"GET ", b"POST ", b"PUT ")):
            print("sent", data.split(b"\r\n", 1)[0].decode("ascii"), flush=True)


def exchange(port, method, path, payload=None):
    connection = Sender("127.0.0.1", port, timeout=4)
    try:
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        connection.request(method, path, body=body, headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        raw = response.read(65537)
        print("received", response.status)
        if len(raw) > 65536:
            raise ValueError("Ответ слишком велик для учебного набора.")
        return response.status, json.loads(raw) if response.status < 300 else None
    finally:
        connection.close()


def verify(stage, port, seed):
    def expect(method, path, code, expected, payload=None):
        status, data = exchange(port, method, path, payload)
        if status in (200, 201):
            rows = data if isinstance(data, list) else [data]
            if any(not isinstance(row, dict) or type(row.get("id")) is not int for row in rows):
                raise ValueError(f"{method} {path}: ожидаются записи с целочисленным id.")
        if status != code or data != expected:
            if seed and path == "/notes" and expected == [] and status == 200:
                raise ValueError("Список уже заполнен. Запись отменена. Нужен свежий процесс.")
            raise ValueError(f"{method} {path}: ожидались HTTP {code} и данные этапа {stage}. "
                             "Сверьте порт, версию и порядок загрузки.")
        if isinstance(data, list):
            print("id", [row["id"] for row in data])

    if seed:
        expect("GET", "/notes", 200, [])
        for row in ROWS:
            title = "  " + row["title"] + " "
            expect("POST", "/notes", 201, row, dict(title=title, body=row["body"]))
        expect("PUT", "/notes/2", 200, dict(ROWS[1], body="  x  "),
               dict(title=" my  java ", body="  x  "))
        expect("PUT", "/notes/2", 200, ROWS[1], dict(title=" my  java ", body=""))
        for method, path in (("PUT", "/notes/2"), ("POST", "/notes")):
            expect(method, path, 400, None, dict(title="  ", body="x"))
            expect("GET", "/notes", 200, ROWS)

    expect("GET", "/notes", 200, ROWS)
    for query, selected in (("java", [ROWS[1], ROWS[3]]), ("Java", [ROWS[0]]), ("JAVA", [])):
        expect("GET", "/notes?q=" + query, 200, selected if stage == "B" else ROWS)
    if stage == "B":
        expect("GET", "/notes?q=", 400, None)
    else:
        expect("GET", "/notes?q=", 200, ROWS)
    expect("GET", "/notes", 200, ROWS)
    print(f"OK. Наблюдаемое поведение {stage}.", "Запись и чтение." if seed else "Только чтение.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("A", "B"))
    cli.add_argument("--seed", action="store_true", help="записать учебные данные на пустом сервере")
    cli.add_argument("--port", type=int, default=8080)
    args = cli.parse_args()
    if not 1 <= args.port <= 65535:
        cli.error("Недопустимый порт")
    try:
        verify(args.stage, args.port, args.seed)
    except (HTTPException, OSError, ValueError) as err:
        sys.exit(f"Стоп. {err}")
