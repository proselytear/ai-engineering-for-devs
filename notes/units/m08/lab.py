"""Проверка A1 на учебной записи или на отдельной локальной копии notes."""
import argparse
from copy import deepcopy
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
NOTES = HERE.parents[1]
DEFAULT_BODY = "  вторая версия  "
LIMIT = 65536


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(path):
    require(path.is_file() and path.stat().st_size <= LIMIT, "Нужен файл JSON до 64 КиБ.")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def show(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def scenario(body):
    require(isinstance(body, str) and 0 < len(body) <= 128 and body.strip(" ")
            and body != body.strip(" "), "Укажите непустой текст до 128 знаков с пробелом U+0020 с края.")
    return [
        ("POST", "  Обзор  API  ", "  первая версия  "),
        ("POST", "", "отказ создания"),
        ("POST", "   ", "отказ создания"),
        ("PUT", "", "отказ замены"),
        ("PUT", "   ", "отказ замены"),
        ("PUT", " \tИтог  API  ", body),
    ]


def evaluate(record, *, verbose=True, diagnostics=sys.stderr):
    """Ожидания выводим из входа и A1, без ответа сервера и без кода Java."""
    require(isinstance(record, dict), "Нужна запись опыта в виде объекта.")
    requests = scenario(record.get("put_body"))
    rows = record.get("observations")
    require(isinstance(rows, list) and len(rows) == len(requests),
            "Нужны все шесть наблюдений в порядке опыта.")
    failures = []
    expected = []
    for i, ((method, title, body), row) in enumerate(zip(requests, rows), 1):
        require(isinstance(row, dict) and {"status", "after"} <= row.keys(),
                f"Шаг {i}. Не хватает статуса или снимка GET.")
        normalized = title.strip(" ")
        status = (201 if method == "POST" else 200) if normalized else 400
        checks = {"status": status}
        if normalized:
            expected = [{"id": 1, "title": normalized, "body": body}]
            checks["reply"] = expected[0]
        checks["after"] = expected
        if verbose:
            print(f"{i}. {method} title={show(title)} body={show(body)}"
                  f"  HTTP {row['status']}  GET {show(row['after'])}")
        for field, want in checks.items():
            got = row.get(field)
            if show(got) != show(want):
                failures.append((i, field))
                print(f"Расхождение на шаге {i}, {field}. Ожидалось {show(want)}, получено {show(got)}.",
                      file=diagnostics)
    return failures


def controls():
    good = load(HERE / "sample.json")
    print("Учебная запись. Проверяем ответ на запись и последующий GET /notes.")
    require(not evaluate(good), "Исходная запись не соответствует A1.")
    mutant = deepcopy(good)
    last = mutant["observations"][-1]
    for note in (last["reply"], last["after"][0]):
        note["body"] = note["body"].strip(" ")
    print("Контрольная подмена. HTTP-статусы прежние. Ниже ожидаются два расхождения.", flush=True)
    require(evaluate(mutant, verbose=False, diagnostics=sys.stdout) == [(6, "reply"), (6, "after")],
            "Проверьте сравнение body в ответе и при чтении.")
    print("Контроль пройден. На образце проверка различила версии. Запуска приложения не было.")


def exchange(port, method, path, payload=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        raw = None if payload is None else show(payload).encode("utf-8")
        connection.request(method, path, raw, {"Content-Type": "application/json"})
        reply = connection.getresponse()
        data = reply.read(LIMIT + 1)
        require(len(data) <= LIMIT, "Слишком большой ответ. Проверьте копию notes.")
        require(not 300 <= reply.status < 400, "Перенаправление. Проверьте локальный порт.")
        if method == "GET":
            require(reply.status == 200 and reply.headers.get_content_type() == "application/json",
                    "Не получен список заметок в JSON с кодом 200.")
        if reply.status in (200, 201):
            return reply.status, json.loads(data.decode("utf-8"))
        return reply.status, None
    finally:
        connection.close()


def capture(port, body):
    requests = scenario(body)
    require(1024 <= port <= 65535, "Проверьте номер локального порта.")
    _, before = exchange(port, "GET", "/notes")
    require(before == [], "Ожидался пустой список на свежем экземпляре notes. Запросов записи не было.")
    rows = []
    for method, title, text in requests:
        path = "/notes" if method == "POST" else "/notes/1"
        status, reply = exchange(port, method, path, {"title": title, "body": text})
        _, after = exchange(port, "GET", "/notes")
        row = {"status": status, "after": after}
        if reply is not None:
            row["reply"] = reply
        rows.append(row)
        if len(rows) == 1:
            require(status == 201 and isinstance(reply, dict) and reply.get("id") == 1,
                    f"Первый POST дал HTTP {status}. Нужна новая копия с первой заметкой id=1.")
    return {"put_body": body, "observations": rows}


def handoff():
    source = "harness/specs/B1.md"
    decisions = load(NOTES / "harness/decisions.json")
    entry = decisions.get("B") if isinstance(decisions, dict) else None
    require(isinstance(entry, dict) and entry.get("spec_rev") == "B1"
            and entry.get("source") == source, "В решении B нет согласованной ссылки на B1.")
    path = NOTES / source
    require(path.resolve() == path and path.is_file(), "Проверьте путь к B1.")
    digest = sha256(path.read_bytes()).hexdigest()
    require(entry.get("sha256") == digest, "Байты B1 расходятся с решением. Сверьте версию и окончания строк.")
    print(f"feature_trace_id=B spec_rev=B1 source={source} sha256={digest}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", type=Path, help="Сверить запись опыта с A1")
    mode.add_argument("--http", action="store_true", help="Изменить данные пустой учебной копии на 127.0.0.1")
    mode.add_argument("--handoff", action="store_true", help="Сверить ссылку и SHA-256 для B1")
    parser.add_argument("--port", type=int, help="Порт учебной копии, по умолчанию 8080")
    parser.add_argument("--body", help="Своё значение body успешного PUT с пробелом с края")
    args = parser.parse_args()
    if not args.http and (args.port is not None or args.body is not None):
        parser.error("--port и --body применимы с --http.")
    try:
        if args.handoff:
            handoff()
        elif args.http or args.check:
            if args.http:
                record = capture(8080 if args.port is None else args.port,
                                 DEFAULT_BODY if args.body is None else args.body)
                print(json.dumps(record, ensure_ascii=False, indent=2))
            else:
                record = load(args.check)
            if evaluate(record, verbose=not args.http):
                return 1
            print("Шесть наблюдений согласуются с A1.", file=sys.stderr if args.http else sys.stdout)
        else:
            controls()
        return 0
    except (OSError, ValueError, HTTPException, RecursionError) as error:
        print(f"Проверка остановлена. {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
