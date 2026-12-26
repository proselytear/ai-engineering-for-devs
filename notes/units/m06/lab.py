"""Сверка четырёх прогнозов и явных связей в документах. Python 3.11+, без сети."""
import argparse
import json
from pathlib import Path
import re
import sys

EXAMPLE = Path(__file__).resolve().parent / "example/A1"
# Независимые ожидаемые данные для четырёх опытов из clarification.md.
# Это ожидаемые состояния, фактическое поведение проверим на кандидате.
EXPECTED = {
    "POST/201": ("Список  дел", "  Новое  "),
    "POST/400": (None, None),
    "PUT/200": ("Список  дел", "  Новое  "),
    "PUT/400": ("План", "Раньше"),
}
PLAN = re.compile(r"- (POST|PUT)/(\d{3}) (.+)")
TASK = re.compile(r"- \[ \] (T\d+) \[US\d+\] (POST|PUT)/(\d{3}) (.+)")


def load(folder):
    docs = {}
    for name in ("spec", "plan", "tasks"):
        path = folder / f"{name}.md"
        if not path.is_file() or path.stat().st_size > 512_000:
            raise ValueError(f"{path}: нужен обычный файл до 512000 байт.")
        rows = [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines()]
        for key, value in (("feature_trace_id", "A"), ("spec_rev", "A1")):
            found = [s for s in rows if re.match(rf"^{key}\s*=", s)]
            if found != [f"{key} = {value}"]:
                raise ValueError(f"{name}.md: нужна одна отдельная строка {key} = {value}.")
        docs[name] = rows
    return docs


def forecast(rows):
    states = {}
    for n, line in enumerate(rows, 1):
        if not re.match(r"^\|\s*(POST|PUT)/", line):
            continue
        cells = [s.strip() for s in line.strip("|").split("|")]
        if len(cells) != 3 or cells[0] not in EXPECTED:
            raise ValueError(f"spec.md, строка {n}: проверьте код исхода и три столбца.")
        key, title, body = cells
        if key in states:
            raise ValueError(f"spec.md: прогноз {key} повторяется.")
        try:
            states[key] = (json.loads(title), json.loads(body))
        except (ValueError, RecursionError):
            raise ValueError(f"spec.md, строка {n}: значения пишут в двойных кавычках или null.") from None
    return states


def inspect(docs):
    states = forecast(docs["spec"])
    plan = set()
    links = {}
    ids = set()
    for n, row in enumerate(docs["plan"], 1):
        if match := PLAN.fullmatch(row):
            verb, code, action = match.groups()
            if action.strip() == "?":
                raise ValueError(f"plan.md, строка {n}: опишите действие для {verb}/{code} вместо ?.")
            plan.add(f"{verb}/{code}")
    for n, row in enumerate(docs["tasks"], 1):
        if match := TASK.fullmatch(row):
            number, verb, code, action = match.groups()
            if not re.fullmatch(r"T[0-9]{3}", number):
                raise ValueError(f"tasks.md, строка {n}: в номере {number} после T нужны три цифры.")
            if action.strip() == "?":
                raise ValueError(f"tasks.md, строка {n}: заполните поручение {number} для {verb}/{code}.")
            if number in ids:
                raise ValueError(f"tasks.md: повтор номера {number}.")
            ids.add(number)
            links.setdefault(f"{verb}/{code}", []).append(number)
    errors = []
    for key in sorted((plan | links.keys()) - EXPECTED.keys()):
        errors.append(f"{key}: нет такого исхода в четырёх контрольных случаях.")
    for key, pair in EXPECTED.items():
        if key not in states:
            errors.append(f"{key}: нет прогноза в spec.md.")
        elif states[key] != pair:
            changed = [field for field, a, b in zip(("title", "body"), states[key], pair) if a != b]
            errors.append(f"{key}: проверьте состояние после операции ({', '.join(changed)}).")
        if key not in plan:
            ref = ", ".join(links.get(key, []))
            errors.append(f"{key}: нет шага в plan.md." + (f" В tasks.md осталась ссылка {ref}." if ref else ""))
        if key not in links:
            errors.append(f"{key}: нет поручения в tasks.md.")
    return errors


def omit_put(docs):
    # Меняем ровно одно условие в памяти. Остальные документы и файлы не трогаем.
    return {**docs, "plan": [line for line in docs["plan"] if not line.startswith("- PUT/")]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path, help="Каталог с тремя своими документами")
    parser.add_argument("--omit-put", action="store_true", help="Убрать шаги PUT из копии плана в памяти")
    args = parser.parse_args()
    try:
        docs = load(args.check or EXAMPLE)
        errors = inspect(omit_put(docs) if args.omit_put else docs)
        if errors:
            raise ValueError("\n".join(errors))
        if args.check is None:
            negative = inspect(omit_put(docs))
            if len(negative) != 2 or not all(msg.startswith(key + ": нет шага в plan.md.")
                                              for msg, key in zip(negative, ("PUT/200", "PUT/400"))):
                raise ValueError("Контроль не отличил удаление PUT из плана.")
            print("Учебный пример. Копия без PUT отклонена по двум причинам:")
            print(*negative, sep="\n")
        print("Указанный комплект." if args.check else "Исходный учебный комплект.")
        print("A / A1. Совпали четыре прогноза, у каждого есть метки в плане и задачах.")
        print("Содержание действий, отсутствие записи и работу приложения проверьте отдельно.")
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Нужна сверка. {exc}\n")


if __name__ == "__main__":
    main()
