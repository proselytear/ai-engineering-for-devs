"""З00. Проверка записей C1. Без параметров работает без сервиса и записи на диск."""
import argparse
import json
from pathlib import Path
import runpy
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
NOTES = HERE.parents[1]
WORK = NOTES / ".work" / "outro"


def read(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def expected(limit):
    return f"/notes?q=Map&limit={limit}", [2, 3, 4][:limit]


def verdict(row, limit):
    """Сначала принадлежность и отправка, затем ответ. Причина сбоя требует разбора."""
    path, ids = expected(limit)
    if row["feature_trace_id"] != "C" or row["spec_rev"] != "C1":
        return "другое изменение или редакция"
    if row["sent"] != path:
        return "другой запрос"
    if type(row["status"]) is not int or row["status"] != 200:
        return "статус"
    got = row["ids"]
    if not isinstance(got, list) or not all(type(i) is int for i in got):
        return "формат id"
    if got == ids:
        return "принять"
    return "порядок" if sorted(got) == ids else "состав"


def offline():
    notes = read("notes.json")
    matches = [i for i, n in enumerate(notes, 1) if "Map" in n["title"]]
    require(matches == [2, 3, 4] and len(notes) == 4, "Изменились входы C1")
    rows = read("observations.json")
    reasons = ["принять", "состав", "порядок", "другое изменение или редакция",
               "другой запрос", "состав"]
    require(len(rows) == len(reasons), "Нужны шесть записей")
    for number, (row, reason) in enumerate(zip(rows, reasons), 1):
        actual = verdict(row, 2)
        print(number, row["spec_rev"], row["sent"], row["status"], row["ids"], actual)
        require(actual == reason, f"Запись {number}: ожидалось решение «{reason}»")
    print("Учебные наблюдения сверены. Проверка Java и вызов модели не выполнялись.")


def trial(rule):
    """Проверка передачи данных через реальный Hooks.review, HTTP здесь записанный."""
    sys.path.insert(0, str(NOTES))
    from harness import Hooks, run

    # Одинаковое содержимое ответа модели не устраняет ошибку передачи.
    for limit in (2, 1):
        path, _ = expected(limit)
        for label in ("current", "old_feature", "revision", "other_run", "lost", "changed"):
            def review(result):
                packet = {k: result[k] for k in ("feature_trace_id", "spec_rev", "run_id")}
                packet["sent"] = path
                if label == "old_feature":
                    packet["feature_trace_id"] = "B"
                elif label == "revision":
                    packet["spec_rev"] = "B1"
                elif label == "other_run":
                    packet["run_id"] = "previous"
                elif label == "lost":
                    packet["sent"] = "/notes?q=Map"
                elif label == "changed":
                    packet["sent"] = expected(3 - limit)[0]
                return rule(result, packet, path)

            result = run("C", hooks=Hooks(review=review), task_id="C-handoff", work=WORK)
            want = ("ok", "complete") if label == "current" else ("denied", "review")
            got = result["status"], result["reason"]
            print(f"limit={limit} {label}: {got[0]}/{got[1]}  {result['run_id']}")
            require(got == want and result["spec_rev"] == "C1" and result["sends"] == 1,
                    f"Передача {label}: ожидалось {want}. Проверьте правило и журнал запуска.")
    print("Проверена связь отчёта с попыткой. Режим replay. Содержание выдачи проверяется отдельно.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ids", type=int, nargs="+", help="ваш прогноз id при q=Map и limit=1")
    mode.add_argument("--guard", type=Path, help="явно запустить своё локальное правило allow")
    args = parser.parse_args()
    if args.ids is not None:
        path, ids = expected(1)
        require(args.ids == ids, f"{path}: проверьте регистр и момент ограничения списка.")
        print(path, ids, "Прогноз совпал с C1.")
    elif args.guard:
        trial(runpy.run_path(str(args.guard))["allow"])
    else:
        offline()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ImportError, KeyError, TypeError, SyntaxError) as error:
        sys.exit(f"Проверка остановлена. {error}")
