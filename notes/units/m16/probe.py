"""Чтение и запись только на явно выбранном пустом учебном сервере."""
import argparse
from http.client import HTTPConnection, HTTPException
import json
import sys


def exchange(port, method, suffix, fields):
    conn = HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        body = json.dumps(fields).encode() if fields is not None else None
        conn.request(method, "/notes" + suffix, body, {"Content-Type": "application/json"})
        response = conn.getresponse()
        data = response.read(65_537)
        if len(data) > 65_536:
            raise ValueError("Слишком большой ответ")
        return response.status, json.loads(data) if response.status in (200, 201) else None
    finally:
        conn.close()


def probe(send):
    def expect(method, suffix, code, wanted, fields=None):
        status, rows = send(method, suffix, fields)
        label = f"{method} /notes{suffix}"
        if status != code:
            raise ValueError(f"{label} дал HTTP {status}, ожидался {code}")
        if isinstance(wanted, list):
            if not isinstance(rows, list) or any(
                    not isinstance(r, dict) or type(r.get("id")) is not int for r in rows):
                raise ValueError("Нужен список записей с целыми id")
            if not wanted and rows:
                raise ValueError("Список уже заполнен. Никаких записей не сделано.")
            ids = [r["id"] for r in rows]
            print(label, status, ids)
            if ids != [r["id"] for r in wanted]:
                raise ValueError(f"Ожидались id {[r['id'] for r in wanted]}")
        else:
            print(label, status)
        if rows != wanted:
            raise ValueError(f"{label} изменил состав или содержимое полей")

    expect("GET", "", 200, [])
    saved = []
    for i, (title, body) in enumerate([
        (" MyCat ", "  A  "), ("Mycat", "B"), ("Other", "Cat"), ("Cat  log", "D")
    ], 1):
        note = dict(id=i, title=title.strip(" "), body=body)
        expect("POST", "", 201, note, dict(title=title, body=body))
        saved.append(note)
    expect("GET", "", 200, saved)
    expect("GET", "?q=Cat", 200, [saved[0], saved[3]])
    expect("GET", "?q=cat", 200, [saved[1]])
    expect("GET", "?q=", 400, None)
    expect("POST", "", 400, None, dict(title="  ", body="X"))
    expect("GET", "", 200, saved)
    expect("PUT", "/1", 400, None, dict(title="  ", body="Y"))
    expect("GET", "", 200, saved)
    saved[0] = dict(id=1, title="No  match", body=" Cat ")
    expect("PUT", "/1", 200, saved[0], dict(title=" No  match ", body=" Cat "))
    expect("GET", "", 200, saved)
    expect("GET", "?q=Cat", 200, [saved[3]])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fresh", action="store_true", required=True,
                     help="Создать и заменить учебные записи в новом процессе Notes")
    cli.add_argument("--port", type=int, choices=[8080, 8081], default=8080)
    args = cli.parse_args()
    try:
        probe(lambda *request: exchange(args.port, *request))
    except (OSError, ValueError, HTTPException) as err:
        sys.exit(f"Проверка прервана. {err} Перед повтором перезапустите свой сервер.")
