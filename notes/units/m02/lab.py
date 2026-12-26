"""Проверка ответов для одной учебной записи. Сеть и модель не нужны."""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
METHODS = ("POST", "PUT")
QUESTION = ("Перед выбором исхода проверь, совместим ли с записью "
            "противоположный результат для запрошенной операции.")


def read(path):
    return path.read_text(encoding="utf-8-sig")


def read_reply(path):
    raw = read(path)
    if not raw.strip():
        raise ValueError(f"{path.name} пуст. Проверьте, получен ли ответ.")
    return raw


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Есть повторяющиеся имена полей.")
    return result


def decode(raw):
    try:
        return json.loads(raw, object_pairs_hook=unique_fields)
    except json.JSONDecodeError as error:
        raise ValueError(f"Ожидался JSON без обрамления. Строка {error.lineno}, "
                         f"столбец {error.colno}.") from error


def answer(raw, schema):
    """Проверяем только правила из schema.json этого занятия."""
    item = decode(raw)
    if not isinstance(item, dict) or set(item) != set(schema["required"]):
        raise ValueError("Нужен объект ровно с полями operation, outcome, evidence.")
    for name in ("operation", "outcome"):
        if item[name] not in schema["properties"][name]["enum"]:
            raise ValueError(f"Недопустимое значение {name}. Сверьтесь со схемой.")
    if item["evidence"] is not None and not isinstance(item["evidence"], str):
        raise ValueError("Поле evidence допускает строку или null.")
    return item


def source():
    record = read(HERE / "record.txt").rstrip("\n")
    lines = record.splitlines()
    body = {"title": "  ", "body": "draft"}
    if (len(lines) != 5 or lines[0] != "POST /notes" or decode(lines[1]) != body
            or lines[2] != "" or lines[3] != "HTTP 201"
            or decode(lines[4]) != dict(body, id=1)):
        raise ValueError("Запись изменилась. Проверка рассчитана на исходный POST из М01.")
    return record


def check(raw, operation, schema, record):
    try:
        item = answer(raw, schema)
    except (ValueError, RecursionError) as error:
        return "форма", str(error)

    if item["operation"] != operation:
        return "операция", "Поле operation не совпадает с вопросом."

    # Для этого опыта есть ровно один обмен. Статус связан с методом запроса.
    observed, _, _, status, _ = record.splitlines()
    quote = item["evidence"]
    if operation != observed.split()[0]:
        if item["outcome"] != "не установлено":
            return "вывод", f"Статус относится к {observed}. По нему нельзя судить о {operation}."
        if quote is not None:
            return "основание", "При нехватке данных нужен null без кавычек."
        return "принято", f"Для {operation} нет наблюдения. Неопределённость сохранена."
    if item["outcome"] != "принят":
        return "вывод", f"Для {observed} есть подтверждение принятия запроса."
    if quote != status:
        return "основание", "Нужна точная непустая строка статуса из записи."
    return "принято", f"{status} подтверждает принятие именно {observed}."


def controls(schema, record):
    # У всех четырёх входов один источник, у двух шаблонов одна разница.
    first = read(HERE / "v1.txt")
    second = read(HERE / "v2.txt")
    if (first.count("{operation}") != 1 or first.count("{record}") != 1
            or QUESTION in first or second.count(QUESTION) != 1
            or second.replace(QUESTION + "\n", "") != first):
        raise ValueError("Проверьте места подстановки и единственное уточнение в v2.")
    for ver, template in (("v1", first), ("v2", second)):
        for method in METHODS:
            name = f"{ver}-{method.lower()}.txt"
            expected = template.replace("{operation}", method).replace("{record}", record)
            if read(HERE / name) != expected:
                raise ValueError(f"{name} отличается от подстановки в шаблон.")
    print("Сверены два шаблона и четыре готовых запроса.")
    cases = [("POST", "принято"), ("PUT", "вывод"), ("PUT", "принято"),
             ("POST", "основание"), ("POST", "форма")]
    for number, (method, expected) in enumerate(cases, 1):
        name = f"{number:02}.json"
        raw = read(HERE / "examples" / name)
        stage, why = check(raw, method, schema, record)
        print(f"{name} [{method}] {stage}. {why}")
        if stage != expected:
            raise ValueError(f"В {name} ожидался результат «{expected}».")
    print("Учебные проверки совпали с ожиданиями. Вызовов модели не было.")


def series(folder, schema, record):
    for version in ("v1", "v2"):
        valid = 0
        passed = {"POST": 0, "PUT": 0}
        for method in METHODS:
            for turn in (1, 2):
                name = f"{version}-{method.lower()}-{turn}.txt"
                raw = read_reply(folder / name)
                stage, why = check(raw, method, schema, record)
                print(f"{name} → {stage}. {why}")
                valid += stage != "форма"
                passed[method] += stage == "принято"
        print(f"{version} | форма {valid}/4 | POST {passed['POST']}/2 | PUT {passed['PUT']}/2")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", nargs=2, metavar=("METHOD", "FILE"),
                      help="проверить форму и обоснование для POST или PUT")
    mode.add_argument("--form", type=Path, help="проверить только форму JSON")
    mode.add_argument("--series", type=Path, help="сравнить восемь ответов из каталога")
    args = parser.parse_args()
    schema = decode(read(HERE / "schema.json"))
    if args.form:
        answer(read_reply(args.form), schema)
        print("Форма соблюдена. Содержание не проверялось.")
        return 0
    record = source()
    if args.check:
        method, filename = args.check
        if method not in METHODS:
            parser.error("Укажите POST или PUT из вопроса.")
        stage, why = check(read_reply(Path(filename)), method, schema, record)
        print(f"{stage.capitalize()}. {why}")
        return 0 if stage == "принято" else 1
    if args.series:
        series(args.series, schema, record)
    else:
        controls(schema, record)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RecursionError, KeyError, TypeError) as error:
        print(f"Проверка остановлена. {error}", file=sys.stderr)
        sys.exit(1)
