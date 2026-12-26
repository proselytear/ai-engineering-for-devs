"""Проверка двух независимых серий запросов к исходной версии Notes."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
WORK = HERE.parents[1] / ".work" / "m05"
BODY = "  текст  "
FIRST = {"title": "Лист", "body": BODY}
SECOND = {"title": "Маяк", "body": "контроль"}
DEFAULT_TITLE = "  "


def series(method, title):
    """План запросов и независимо заданные ожидания для состояния до изменения."""
    create = method == "POST"
    target = 3 if create else 1
    path = "/notes" if create else "/notes/1"
    handler = "create" if create else "replace"
    before = [dict(id=1, **FIRST), dict(id=2, **SECOND)]
    fields = {"title": title, "body": BODY}
    changed = dict(id=target, **fields)
    after = before + [changed] if create else [changed, before[1]]
    rows = []

    def step(verb, uri, sent, name, status, result):
        rows.append(dict(step=f"{method}-{len(rows)+1:02d}", method=verb, path=uri,
                         request=sent, handler=name, status=status, response=result))

    step("GET", "/notes", None, "list", 200, [])
    step("POST", "/notes", FIRST, "create", 201, before[0])
    step("POST", "/notes", SECOND, "create", 201, before[1])
    step("GET", "/notes", None, "list", 200, before)
    step(method, path, dict(title=7, body=BODY), handler, 400, None)
    step("GET", "/notes", None, "list", 200, before)
    step(method, path, fields, handler, 201 if create else 200, changed)
    step("GET", f"/notes/{target}", None, "get", 200, changed)
    step("GET", "/notes/2", None, "get", 200, before[1])
    step("GET", "/notes", None, "list", 200, after)
    return rows


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False)


def load(path):
    if not path.is_file() or path.stat().st_size > 256_000:
        raise ValueError("Нужен файл JSON до 256 КБ с двумя сериями.")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def check(rows, title):
    expected = series("POST", title) + series("PUT", title)
    if not isinstance(rows, list) or len(rows) != len(expected):
        raise ValueError("Ожидаются 20 шагов, сначала POST, затем PUT.")
    for ref, actual in zip(expected, rows):
        if not isinstance(actual, dict) or actual.keys() != ref.keys():
            raise ValueError(f"{ref['step']} | Проверьте набор полей события.")
        for field, value in ref.items():
            if encode(actual[field]) != encode(value):
                raise ValueError(f"{ref['step']} | {field} | ожидалось {encode(value)}, "
                                 f"получено {encode(actual[field])}")


def demonstrate(rows):
    for row in rows:
        print(f"{row['step']}  {row['method']} {row['path']}  #{row['handler']}  "
              f"{row['status']}  {encode(row['response'])}")
    # При том же успешном ответе PUT подменим только результат чтения.
    broken = deepcopy(rows)
    read = next(item for item in broken if item["step"] == "PUT-08")
    read["response"]["title"] = FIRST["title"]
    try:
        check(broken, DEFAULT_TITLE)
    except ValueError as exc:
        if not str(exc).startswith("PUT-08 | response"):
            raise
        print(f"Учебная подмена обнаружена. {exc}")
    else:
        raise ValueError("Проверка пропустила старое значение при чтении.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", type=Path, metavar="ФАЙЛ", help="сверить свою запись JSON")
    mode.add_argument("--build", action="store_true", help="собрать копию приложения через Maven")
    mode.add_argument("--live", action="store_true", help="отправить запросы двум новым локальным JVM")
    parser.add_argument("--title", default=DEFAULT_TITLE, help="заголовок на шаге 07 обеих серий")
    args = parser.parse_args()
    if args.title != DEFAULT_TITLE and not (args.live or args.check):
        parser.error("--title применяется с --live или --check")
    if len(args.title) > 128:
        parser.error("Для небольшого журнала опыта ограничьте --title 128 символами.")
    try:
        if args.build or args.live:
            sys.dont_write_bytecode = True
            import local_java
            if args.build:
                local_java.build(HERE.parents[1] / "app", WORK)
                return
            plans = [series(method, args.title) for method in ("POST", "PUT")]
            path = local_java.capture(HERE.parents[1] / "app", WORK, plans)
        else:
            path = args.check or HERE / "observations.json"
        rows = load(path)
        check(rows, args.title)
        print(f"{path.name} | обе серии совпали с ожиданиями для title={encode(args.title)}.")
        if not args.check and not args.live:
            demonstrate(rows)
    except (OSError, ValueError, RecursionError, RuntimeError) as exc:
        parser.exit(1, f"Проверка остановлена. {exc}\n")


if __name__ == "__main__":
    main()
