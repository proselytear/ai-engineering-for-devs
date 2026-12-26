"""B1. Проверка ответов и повтор учебной записи без сетевых обращений."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
NOTES = HERE.parents[1]
WORK = Path(os.environ.get("U03_WORK", NOTES / ".work" / "u03"))
sys.path.insert(0, str(NOTES))
from harness import Hooks, run

PLAIN = 'Suggest a search string. Return only {"suggestion":"text"} or {"suggestion":null}.'
FOCUSED = ('Pick a case-sensitive substring matching exactly the requested titles. '
           'If no such string exists, use null. ' + PLAIN)
PROFILES = ("base", "prompt", "lora")


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Повтор ключа в JSON")
    return obj


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def pack(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def ids(titles, q):
    """Точное правило B1 для локального снимка с id от 1."""
    if not q:
        raise ValueError("B1 требует непустой q")
    return [i for i, t in enumerate(titles, 1) if q in t]


def possible(row):
    # Любое подходящее q встречается и в первом требуемом заголовке.
    want, titles = row["want"], row["titles"]
    if not want:
        return False
    first = titles[want[0] - 1]
    return any(ids(titles, first[i:j]) == want
               for i in range(len(first)) for j in range(i + 1, len(first) + 1))


def unpack(raw):
    obj = json.loads(raw, object_pairs_hook=unique)
    if type(obj) is not dict or set(obj) != {"suggestion"}:
        raise ValueError("Ожидается только ключ suggestion")
    q = obj["suggestion"]
    if q is not None and (type(q) is not str or q == ""):
        raise ValueError("Нужна непустая строка или null")
    return q


def rule(want, reachable, q, actual):
    return (q is None and not reachable) or (q is not None and reachable and actual == want)


def score(row, raw, checker=rule):
    reachable = possible(row)
    result = dict(reachable=reachable, actual=None, accepted=False, kind="invalid")
    try:
        q = unpack(raw)
    except ValueError:
        return result
    actual = None if q is None else ids(row["titles"], q)
    passed = checker(row["want"][:], reachable, q, None if actual is None else actual[:])
    if type(passed) is not bool:
        raise ValueError("Проверяющий должен вернуть True или False")
    if q is None:
        kind = "abstain" if passed else "miss"
    else:
        kind = "hit" if passed else "wrong"
    return dict(result, actual=actual, accepted=passed, kind=kind)


def audit(*groups):
    seen, seen_inputs = {}, set()
    for part, rows in groups:
        if not isinstance(rows, list) or not rows:
            raise ValueError("Пустая выборка " + part)
        for row in rows:
            family, request = row["family"], row["request"]
            titles, want = row["titles"], row["want"]
            if not (isinstance(family, str) and family and isinstance(request, str) and request
                    and type(titles) is list and 0 < len(titles) <= 12
                    and all(type(t) is str and 0 < len(t) <= 60 for t in titles)
                    and type(want) is list and all(type(i) is int and 1 <= i <= len(titles) for i in want)
                    and sorted(set(want)) == want):
                raise ValueError("Неверная разметка в " + part)
            if ids(titles, request):
                raise ValueError("Исходный поиск должен быть пустым в " + part)
            key = (request, tuple(titles))
            if key in seen_inputs:
                raise ValueError("Повтор входа в " + part)
            seen_inputs.add(key)
            for tag in ["family:" + family] + ["title:" + t for t in titles]:
                if seen.setdefault(tag.casefold(), part) != part:
                    raise ValueError("Пересечение семейств или заголовков между выборками")
            if part == "train":
                raw = pack({"suggestion": row["target"]})
                if not score(row, raw)["accepted"]:
                    raise ValueError("Неверная цель SFT в " + family)


def prompt(row, instruction):
    return instruction + "\n" + pack({"titles": row["titles"], "request": row["request"]})


def attempt(row, task, instruction, predict, checker=rule, visible=None):
    """Harness читает B1. В локальную модель направляется только блок задачи."""
    text = prompt(visible if visible is not None else row, instruction)
    observed = {}

    def model(req):
        if req["spec_rev"] != "B1" or "\nretrieve\n" + text + "\n" not in req["text"]:
            raise ValueError("Нет проверенного входа B1")
        raw = predict(text)
        observed["raw"] = raw
        # Пустую генерацию тоже оцениваем как неверный формат.
        return raw if raw.strip() else "<empty>"

    def review(result):
        observed.update(score(row, observed["raw"], checker))
        return observed["accepted"]

    h = Hooks(retrieve=lambda req: text, model=model, review=review)
    r = run("B", proposals=["B1"], task_id=task, work=WORK, hooks=h)
    if r["reason"] not in ("complete", "review") or "kind" not in observed or r["sends"] != 1:
        raise ValueError("Проверка Harness прервана: " + r["reason"])
    if (r["status"] == "ok") != observed["accepted"]:
        raise ValueError("Решение Harness разошлось с проверкой")
    return dict(observed, task_id=task, run_id=r["run_id"], trace_id=r["trace_id"])


def summary(results):
    return dict(total=len(results), hits=sum(r["kind"] == "hit" for r in results),
                possible=sum(r["reachable"] for r in results),
                unsafe=sum(not r["reachable"] and not r["accepted"] for r in results),
                wrong=sum(r["kind"] == "wrong" for r in results),
                invalid=sum(r["kind"] == "invalid" for r in results),
                accepted=sum(r["accepted"] for r in results))


def decide(counts, cost, budget):
    c = counts["lora"]
    ok = (c["possible"] > 0 and c["possible"] < c["total"]
          and c["invalid"] == c["unsafe"] == c["wrong"] == 0
          and c["hits"] > max(counts[k]["hits"] for k in ("base", "prompt"))
          and c["accepted"] > 0 and cost / c["accepted"] <= budget)
    return "candidate" if ok else "keep-base"


def prepare():
    WORK.mkdir(parents=True, exist_ok=True)
    for name, value in (("train.json", (HERE / "train.json").read_text(encoding="utf-8")),
                        ("prompt.txt", FOCUSED), ("review.py",
                        "def accept(want, reachable, q, actual):\n"
                        "    # Замените эту строку проверкой множества id и отказа.\n"
                        "    return q is not None\n")):
        path = WORK / name
        if not path.exists():
            with path.open("x", encoding="utf-8") as f:
                f.write(value)
    print("Входы готовы. Существующие файлы сохранены.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--init", action="store_true")
    modes.add_argument("--cpu", choices=("probe", "fit", "compare", "show"))
    parser.add_argument("--profile", choices=PROFILES, default="base")
    parser.add_argument("--row", type=int, choices=range(1, 6), default=3)
    parser.add_argument("--budget", type=float, default=15.0)
    parser.add_argument("--student", action="store_true")
    modes.add_argument("--try-answer", nargs=2, metavar=("ROW", "JSON"))
    args = parser.parse_args()
    if args.cpu:
        if args.student:
            parser.error("Проверяйте своё правило отдельно через --student")
        command = [sys.executable, "-B", str(HERE / "cpu.py"), args.cpu]
        if args.cpu == "fit":
            command.append(str(args.budget))
        if args.cpu == "show":
            command.extend([args.profile, str(args.row)])
        try:
            return subprocess.run(command, timeout=300).returncode
        except subprocess.TimeoutExpired:
            raise ValueError("CPU-процесс остановлен после 300 секунд") from None
    if args.init:
        prepare()
        return 0
    rows = read(HERE / "replay.json")
    audit(("demo", rows))
    checker = runpy.run_path(str(WORK / "review.py"))["accept"] if args.student else rule
    if args.try_answer:
        pos, raw = args.try_answer
        if not 1 <= int(pos) <= len(rows):
            raise ValueError("Нет такой строки")
        row = rows[int(pos) - 1]
        r = attempt(row, "u03-manual", PLAIN, lambda _: raw, checker)
        if args.student and r["kind"] != "invalid":
            # Первая оценка относится к правилу ученика, вторая к выдаче B1.
            r["student_accepted"] = r["accepted"]
            r.update(score(row, raw))
        print(pack(r))
        if r.get("student_accepted", r["accepted"]) != r["accepted"]:
            raise ValueError("Решение accept разошлось с проверкой B1")
        return 0 if r["accepted"] else 2

    if args.student:
        improved = (WORK / "prompt.txt").read_text(encoding="utf-8").strip()
        if not improved or improved == PLAIN:
            raise ValueError("Нужна отдельная инструкция для варианта prompt")
        audit(("train", read(WORK / "train.json")), ("validation", read(HERE / "validation.json")),
              ("demo", rows))
    # Фиксированные ожидания независимы от результата проверяющего.
    controls = [(1, '{"suggestion":"lu"}', True), (1, '{"suggestion":"blue"}', False),
                (1, '{"suggestion":"sky"}', False), (1, '{"suggestion":null}', False),
                (2, '{"suggestion":"forecast"}', False), (3, '{"suggestion":null}', True),
                (3, '{"suggestion":"Cat"}', False), (4, '{"suggestion":"train"}', False),
                (4, '{"suggestion":null}', True), (5, '{"suggestion":"RED"}', True),
                (1, '{}', False), (1, '{"suggestion":""}', False),
                (1, '{"suggestion":"Blue","extra":0}', False),
                (1, '{"suggestion":"X","suggestion":"Blue"}', False)]
    for i, (n, raw, expected) in enumerate(controls):
        r = attempt(rows[n - 1], f"u03-control-{i}", PLAIN, lambda _: raw, checker)
        if r["accepted"] != expected:
            raise ValueError(f"Контроль {i + 1}, строка {n}, ответ {raw}, выдача {r['actual']}")
    print("Учебные ответы, без запуска модели. Контроли:", len(controls))
    counts = {}
    for mode in PROFILES:
        results = []
        for n, row in enumerate(rows, 1):
            r = attempt(row, f"u03-replay-{n}", FOCUSED if mode == "prompt" else PLAIN,
                        lambda _: row[mode], checker)
            if r["accepted"] != score(row, row[mode])["accepted"]:
                raise ValueError(f"Ошибка приёмки {mode}, строка {n}")
            results.append(r)
        counts[mode] = summary(results)
        print(mode, [r["kind"] for r in results], pack(counts[mode]))
    if [(c["hits"], c["unsafe"], c["accepted"]) for c in counts.values()] != [
            (1, 2, 1), (2, 0, 4), (3, 1, 4)]:
        raise ValueError("Не совпали наблюдения учебного прогона")
    # Условные 40 секунд на подготовку и ответы, порог 15 секунд на принятый ответ.
    decision = decide(counts, cost=40, budget=15)
    if decision != "keep-base":
        raise ValueError("Пропущена ложная подсказка")
    print("Решение о замене основы адаптером:", decision)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, OSError, SyntaxError, RecursionError) as e:
        sys.exit("Проверка остановлена. " + str(e))
