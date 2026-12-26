"""Парные Evals для B1. Без параметров работает на учебных данных без сети."""
import argparse
from functools import partial
from http.client import HTTPException
import json
from pathlib import Path
import random
import re
import runpy
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from product import example_api, groups, localhost, require, verify
from pairs import card, collect, digest, encode, grade, summarize, unique, visible

START = '''def visible(version, step):
    # Верните bool. Когда предъявить observed в H0 и H1?
    # step принимает значения "predict" и "review".
    return True
'''


def load(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def save(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")


def show(summary):
    print("Сначала G0 (регрессия), затем G1–G3. В паре сначала верный ответ, затем подмена.")
    for v, pairs in summary["table"].items():
        fresh = sum(p == ["зачёт", "зачёт"] for p in pairs[1:])
        marks = [m for p in pairs[1:] for m in p]
        print(v, " | ".join("/".join(p) for p in pairs))
        print(f"  G1–G3 {fresh}/3, пропуски {marks.count('пропуск')}, "
              f"ложные тревоги {marks.count('ложная тревога')}, сбои {marks.count('сбой')}, "
              f"нет вердикта {marks.count('нет вердикта')}")
    print(f"H1 против H0, выигрыши {summary['gains']}, потери {summary['losses']}, "
          f"разность {summary['delta']:+.3f}. Режим {summary['choice']}")


def offline(demo, rule, base, *, reveal=True):
    print("Только имитация. Живых обращений к приложению и модели нет.")
    verify(demo, example_api(), [])
    try:
        verify(demo, example_api(fault=True), [])
    except ValueError as exc:
        require("GET /notes?q=Map" in str(exc), "Проверьте контроль поиска по body")
    else:
        raise ValueError("Оценщик пропустил дефект B")
    print("Продукт на двойниках. Верный принят, поиск по body отклонён.")
    base.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=base) as work:
        for mode, expected in (("copy", "H1"), ("accept", "manual"),
                               ("reject", "manual"), ("exact", "H0")):
            rows = list(collect(demo, mode, work, rule, random.Random(17)))
            # Контролируемый ответ двойника. Отдельно проверяем отказ человека.
            cards = [dict(card(r, demo), grounded=True) for r in rows]
            summary = summarize(demo, rows, cards)
            require(summary["choice"] == expected, f"Неверное решение для {mode}")
            if mode == "copy":
                require(summary["gains"] == 3, "Проверьте фактический запрос H0")
            if not reveal:
                continue
            if mode == "copy":
                print("Двойник копирует наблюдение в прогноз, если оно доступно.")
                show(summary)
            else:
                print(mode, summary["choice"])
        for c in cards:
            c["grounded"] = False
        require(summarize(demo, rows, cards)["choice"] == "manual", "Нет основания для допуска")
        r = next(r for r in rows if r["group"] == 1 and r["field"] == "altered")
        answer = json.loads(r["calls"][1]["answer"])
        answer["extra"] = []
        r["calls"][1]["answer"] = encode(answer)
        require(grade(r, demo[1], True) == "расхождение", "Зачтена неверная причина")
        print("Отказ без основания и при неверных id подтверждён.")


def session(folder, cases, rule, mode, timing):
    require(not (folder / "attempts.jsonl").exists(), "Попытка уже есть. Сохраните все исходы.")
    meta = dict(mode=mode, timing=digest(timing), dataset=digest(encode(cases)),
                evaluator=digest((HERE / "pairs.py").read_text(encoding="utf-8")))
    save(folder / "session.json", meta)
    rng = random.SystemRandom()
    cards, failures = [], 0
    with (folder / "attempts.jsonl").open("x", encoding="utf-8") as out:
        for row in collect(cases, mode, folder, rule, rng):
            out.write(encode(row) + "\n")
            out.flush()
            cards.append(card(row, cases))
            failures += row["calls"][-1]["status"] != "ok"
            print(f"Контроль {len(cards)}/16", flush=True)
    rng.shuffle(cards)
    save(folder / "blind.json", cards)
    print("Прочитайте blind.json, заполните grounded до раскрытия версий. Сбоев", failures)
    if failures:
        raise ValueError("Сбои сохранены в выборке. Не заменяйте попытки.")


def check_trace(folder, call):
    """Запись оценщика должна совпасть с событиями этой попытки Harness."""
    run_id = call["run_id"]
    require(re.fullmatch(r"[a-f0-9]{32}", run_id), "Неверная метка попытки")
    path = folder / "runs" / (run_id + ".jsonl")
    error = f"Нет подтверждения попытки {run_id}. Верните исходный журнал. Пока проверяйте вручную."
    require(path.is_file() and not path.is_symlink(), error)
    events = [json.loads(line, object_pairs_hook=unique)
              for line in path.read_text(encoding="utf-8").splitlines()]
    identity = ("run_id", "trace_id", "task_id", "feature_trace_id", "spec_rev")
    require(events and all(isinstance(e, dict) and all(e.get(k) == call[k] for k in identity)
                           for e in events), error)
    end = events[-1]
    require(end.get("event") == "finish" and
            all(end.get(k) == call[k] for k in ("status", "reason", "reads", "sends")), error)
    if call["status"] == "ok":
        for event, checksum in (("read_finished", "spec_hash"), ("send_started", "harness_hash")):
            require([e.get("sha256") for e in events if e.get("event") == event] == [call[checksum]], error)


def score(folder):
    cases = groups(load(folder / "cases.json"))
    meta = load(folder / "session.json")
    require(meta["dataset"] == digest(encode(cases)), "Изменились входы")
    require(meta["evaluator"] == digest((HERE / "pairs.py").read_text(encoding="utf-8")),
            "Верните исходную версию оценщика")
    lines = (folder / "attempts.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line, object_pairs_hook=unique) for line in lines]
    for row in rows:
        for call in row["calls"]:
            check_trace(folder, call)
    summary = summarize(cases, rows, load(folder / "blind.json"))
    print("Имитация, решение учебное." if meta["mode"] == "copy" else "Локальный прогон агента.")
    show(summary)
    for version in ("H0", "H1"):
        calls = [c for row in rows if row["version"] == version for c in row["calls"]]
        print(version, "передач", sum(c["sends"] for c in calls),
              "секунд с Harness", round(sum(c["seconds"] for c in calls), 2))
        for key in ("tokens_in", "tokens_out"):
            known = [c[key] for c in calls if type(c[key]) is int]
            print(key, sum(known) if known else "?", "нет данных", len(calls)-len(known))
    product = folder / "product.json"
    if product.is_file():
        report = load(product)
        require(report["dataset"] == meta["dataset"], "У продукта другая выборка")
        print("Продукт отдельно.", "Проверки пройдены, сверьте коммит." if report["passed"] is True
              else "Допуска нет. Проверьте стенд и исправьте B при подтверждённом дефекте.")
    else:
        print("Продукт отдельно. В этой серии подтверждения нет.")


def fresh(base, raw, sample):
    """Грубая защита от повторного использования случаев, включая пробы без модели."""
    for path in base.glob("*/session.json"):
        previous = load(path.with_name("cases.json"))
        for g in raw[1:]:
            require(all(g["q"] != old["q"] and g["notes"] != old["notes"] for old in previous[1:]),
                    "Группа уже использовалась для оценки. Нужны новые данные.")
    old_titles = {t for g in sample for t, _ in g["notes"]}
    require(not ({g["q"] for g in sample} & {g["q"] for g in raw[1:]})
            and not (old_titles & {t for g in raw[1:] for t, _ in g["notes"]}),
            "Замените q и заголовки всех трёх новых групп. Демонстрация уже знакома.")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--work", type=Path, default=ROOT/".work"/"m17", help="Каталог своего опыта")
    task = cli.add_mutually_exclusive_group()
    task.add_argument("--init", action="store_true", help="Создать заготовки")
    task.add_argument("--student", action="store_true", help="Проверить своё правило на примере")
    task.add_argument("--dry", metavar="NAME", help="Слепой разбор на учебном двойнике")
    task.add_argument("--live", metavar="NAME", help="Новые данные, локальная Ollama")
    task.add_argument("--product", metavar="NAME", help="Запись в пустое учебное приложение")
    cli.add_argument("--port", type=int, choices=(8080, 8081), help="Порт своей Notes для --product")
    task.add_argument("--score", metavar="NAME", help="Раскрыть версии после оценки grounded")
    args = cli.parse_args()
    if args.port and not args.product:
        cli.error("--port применяется только с --product")
    base = args.work
    sample = load(HERE / "demo.json")
    demo = groups(sample)
    script = base / "timing.py"
    if args.init:
        base.mkdir(parents=True, exist_ok=True)
        for path, text in ((script, START), (base/"cases.json", (HERE/"demo.json").read_text(encoding="utf-8"))):
            if not path.exists():
                with path.open("x", encoding="utf-8") as f:
                    f.write(text)
        print("Допишите visible в timing.py. Заполните cases.json после фиксации правила.")
        return
    name = args.dry or args.product or args.live or args.score
    if name is None and not args.student:
        offline(demo, visible, base)
        return
    if name is not None:
        require(re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", name), "Имя серии из букв ASCII, цифр, _ и -")
        folder = base / name
        if args.score:
            score(folder)
            return
    if not args.product:
        rule = runpy.run_path(str(script))["visible"]
        for v in ("H0", "H1"):
            for step in ("predict", "review"):
                require(rule(v, step) is visible(v, step), f"{v}/{step}: проверьте момент показа")
        if args.student:
            offline(demo, rule, base, reveal=False)
            return
    raw = load(base / "cases.json")
    cases = groups(raw)
    require(raw[0] == sample[0], "Оставьте известную регрессию G0 без изменений")
    if args.live:
        fresh(base, raw, sample)
    folder.mkdir(parents=True, exist_ok=True)
    snapshot = folder / "cases.json"
    if snapshot.exists():
        require(encode(groups(load(snapshot))) == encode(cases), "В серии другие данные")
    else:
        save(snapshot, raw)
    if args.product:
        checks = []
        report = {"passed": False, "dataset": digest(encode(cases)), "checks": checks, "port": args.port or 8080}
        with (folder / "product.json").open("x", encoding="utf-8") as out:
            try:
                verify(cases, partial(localhost, port=report["port"]), checks)
                report["passed"] = True
            finally:
                json.dump(report, out, ensure_ascii=False, indent=2)
        print("Проверки A и B прошли на локальном экземпляре. Проверьте коммит и решение М16.")
        return
    session(folder, cases, rule, "live" if args.live else "copy", script.read_text(encoding="utf-8"))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, IndexError, OSError, SyntaxError, NameError, HTTPException) as exc:
        sys.exit(f"Проверка остановлена. {exc}")
