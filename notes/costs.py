"""Aggregate a local cost diary for B. Missing money values are unknown, not zero."""
import argparse
import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path
import sys

HEADER = ["unit", "category", "run_id", "work_min", "wait_min", "expense", "outcome"]
CATEGORIES = ("product", "harness", "study")


def number(value):
    v = Decimal(value)
    if not v.is_finite() or v < 0:
        raise ValueError(f"Недопустимое значение {value}")
    return v


def summary(path):
    result = {k: [0, 0, 0, 0, 0] for k in CATEGORIES}
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream)
        if next(rows, []) != HEADER:
            raise ValueError("Сверьте имена столбцов с fixtures/costs.csv.")
        for n, row in enumerate(rows, 2):
            if len(row) != len(HEADER):
                raise ValueError(f"Проверьте число полей в строке {n}.")
            unit, group, run, work, wait, money, outcome = [x.strip() for x in row]
            if not (unit and run and outcome and group in result) or run in seen:
                raise ValueError(f"Неполная запись, неверная категория или повтор попытки в строке {n}.")
            seen.add(run)
            entry = result[group]
            entry[0] += 1
            entry[1] += number(work)
            entry[2] += number(wait)
            if money == "?":
                entry[4] += 1
            else:
                entry[3] += number(money)
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("path", type=Path)
    try:
        for group, values in summary(cli.parse_args().path).items():
            runs, work, wait, paid, unknown = values
            if runs:
                print(f"{group} | попыток {runs} | труд {work} чел·мин | ожидание {wait} мин"
                      f" | известные расходы {paid} | без суммы {unknown}")
    except (OSError, InvalidOperation, ValueError, csv.Error) as exc:
        cli.exit(1, f"Проверьте CSV и числа. {exc}\n")
