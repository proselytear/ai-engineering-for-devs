"""Сопоставить статусы и отдельные чтения с требованиями A."""
import argparse
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
POST = "POST /notes"
PUT = "PUT /notes/1"
# Одни и те же условия для двух версий. Менять значения можно в копии записи.
ROUTE = ((POST, 201), (POST, 400), (POST, 400), (POST, 201), (PUT, 400), (PUT, 200))


def load(path):
    if not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Нужен файл JSON до 64 КиБ.")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def show(value):
    return json.dumps(value, ensure_ascii=False)


def plan(steps):
    if not isinstance(steps, list) or len(steps) != len(ROUTE):
        raise ValueError("Нужны все шесть шагов из trace.json.")
    notes = []
    for i, ((op, status), step) in enumerate(zip(ROUTE, steps), 1):
        if not isinstance(step, dict) or step.get("op") != op:
            raise ValueError(f"Шаг {i}. Ожидается {op}.")
        data = step.get("request")
        if (not isinstance(data, dict) or set(data) != {"title", "body"}
                or not all(isinstance(s, str) for s in data.values())):
            raise ValueError(f"Шаг {i}. Нужны строки title и body.")
        title = data["title"].strip(" ")  # Только U+0020 по краям.
        if bool(title) != (status != 400):
            raise ValueError(f"Шаг {i}. Вход больше не проверяет случай с HTTP {status}.")
        if title:
            note = dict(id=len(notes) + 1 if op == POST else 1, title=title, body=data["body"])
            if op == POST:
                notes = [*notes, note]
            else:
                notes = [note, *notes[1:]]
        yield f"{i}. {op}", status, notes


def check_note(prefix, wanted, seen):
    if not isinstance(seen, dict) or set(seen) != set(wanted):
        raise ValueError(f"{prefix}. Нужны только поля id, title, body.")
    for field, value in wanted.items():
        if type(seen[field]) is not type(value) or seen[field] != value:
            raise ValueError(f"{prefix}, id={wanted['id']}, {field}. "
                             f"Ожидалось {show(value)}, получено {show(seen[field])}.")


def compare(label, status, expected, actual_status, reply, actual):
    if type(actual_status) is not int or actual_status != status:
        raise ValueError(f"{label}. Ожидался HTTP {status}, получен {show(actual_status)}.")
    prefix = f"{label} → {status}. GET /notes"
    if not isinstance(actual, list) or len(actual) != len(expected):
        raise ValueError(f"{prefix}. Ожидался список из {len(expected)} записей. Сверьте состояние.")
    for wanted, seen in zip(expected, actual):
        check_note(prefix, wanted, seen)
    if status != 400:
        check_note(f"{label}. Ответ на запись", expected[-1 if status == 201 else 0], reply)
    print(prefix, show(actual))


def call(port, op, data=None):
    method, path = op.split()
    client = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        payload = show(data).encode("utf-8") if data is not None else None
        client.request(method, path, payload, {"Content-Type": "application/json"})
        response = client.getresponse()
        if method != "GET":
            reply = json.loads(response.read(65536)) if response.status in (200, 201) else None
            return response.status, reply
        if response.status != 200:
            raise ValueError(f"GET /notes вернул {response.status}. Проверьте порт Notes API.")
        return json.loads(response.read(65536))
    finally:
        client.close()


def run(trace, port=None):
    if not isinstance(trace, dict):
        raise ValueError("Нужен объект с полями initial и steps.")
    steps = trace.get("steps")
    expected = list(plan(steps))
    initial = call(port, "GET /notes") if port else trace.get("initial")
    if initial != []:
        if port is None:
            raise ValueError("В файле опыта поле initial должно содержать пустой список [].")
        raise ValueError("Нужен пустой список на старте. Запись не выполнялась. Перезапустите свой сервер.")
    for step, (label, status, snapshot) in zip(steps, expected):
        if port:
            actual, reply = call(port, step["op"], step["request"])
            after = call(port, "GET /notes")
        else:
            actual, reply, after = step.get("status"), step.get("reply"), step.get("get")
        compare(label, status, snapshot, actual, reply, after)
    print("Все шесть наблюдений согласуются с A1.")
    return expected[-1]


def demo(trace):
    print("Учебная запись. Сервер не вызывается.")
    last = run(trace)
    bad = load(HERE / "control.json")
    good = trace["steps"][-1]
    if not isinstance(bad, dict) or any(bad.get(k) != good[k] for k in ("op", "request", "status")):
        raise ValueError("У контроля должны совпадать операция, запрос и статус последнего шага.")
    altered = [dict(good["get"][0], body=good["request"]["body"].strip(" ")), *good["get"][1:]]
    if bad.get("get") != altered or bad.get("reply") != altered[0]:
        raise ValueError("Контроль должен отличаться только пробелами body первой записи.")
    try:
        compare(*last, bad["status"], bad["reply"], bad["get"])
    except ValueError as exc:
        print("Контроль обнаружен при том же статусе.", exc)
    else:
        raise ValueError("Проверка пропустила изменение body.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--trace", type=Path, help="Сверить свою копию учебной записи без сети.")
    mode.add_argument("--live", action="store_true", help="Записать учебные данные в свой локальный Notes API.")
    parser.add_argument("--port", type=int, help="Порт сервера при --live, по умолчанию 8080.")
    args = parser.parse_args()
    if args.port is not None and (not args.live or not 1 <= args.port <= 65535):
        parser.error("--port требует --live и номер порта от 1 до 65535.")
    try:
        if args.trace:
            print("Разбор файла без сервера.")
            run(load(args.trace))
        elif args.live:
            port = args.port or 8080
            print(f"Локальный прогон на 127.0.0.1:{port}.")
            run(load(HERE / "trace.json"), port)
        else:
            demo(load(HERE / "trace.json"))
    except (ValueError, OSError, HTTPException, RecursionError) as exc:
        print("Остановлено.", exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
