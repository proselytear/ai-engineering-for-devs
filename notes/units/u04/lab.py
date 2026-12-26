"""У04. По умолчанию только разбор учебных записей, без Java и сети."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
NOTES = HERE.parents[1]
WORK = NOTES / ".work" / "u04"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def ids(titles, q):
    return [i for i, title in enumerate(titles, 1) if q in title]


def possible(titles, target):
    """Все решения на маленьком учебном наборе. Цель не уходит модели."""
    if not target:
        return False
    first = titles[target[0] - 1]
    return any(ids(titles, first[a:b]) == target for a in range(len(first))
               for b in range(a + 1, len(first) + 1))


def unique(fields):
    if len(dict(fields)) != len(fields):
        raise ValueError("Повтор ключа")
    return dict(fields)


def evaluate(titles, target, answer):
    try:
        value = json.loads(answer, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return "invalid", [], False
    if not isinstance(value, dict) or set(value) != {"suggestion"}:
        return "invalid", [], False
    q = value["suggestion"]
    if q is None:
        return "none", [], not possible(titles, target)
    if not isinstance(q, str) or not q:
        return "invalid", [], False
    found = ids(titles, q)
    return ("offer" if found else "unmatched"), found, bool(found) and found == target


def valid_trace(row, titles):
    """Сверка исходного фильтра и явного выбора по B1."""
    q = row["q"]
    if not q or ids(titles, q) or row["original"] != {"status": 200, "ids": []}:
        return False
    hint, choice = row["suggestion"], row["choice"]
    if row["reason"] in ("hit", "offer"):
        if not isinstance(hint, str) or not hint or not ids(titles, hint):
            return False
    elif hint is not None or row["reason"] not in (
            "none", "invalid", "unmatched", "incomplete", "rate", "refused",
            "timeout", "unavailable", "interrupted"):
        return False
    if row["modelPosts"] not in (None, 0 if row["reason"] == "hit" else 1):
        return False
    if choice is None:
        return row["gets"] == [q] and row["after"] is None
    return (choice == hint and row["gets"] == [q, choice]
            and row["after"] == {"status": 200, "ids": ids(titles, choice)})


def controls(data):
    titles = data["titles"]
    for name, task in data["tasks"].items():
        require(task["q"] and not ids(titles, task["q"]), f"{name}: исходный GET не пуст")
        require(possible(titles, task["target"]) == (name in {"pair", "single"}),
                f"{name}: изменилась достижимость целевой выдачи")
    pets, nxt = data["transfers"]["pets"], data["transfers"]["next"]
    require(not possible(pets["titles"], pets["target"]) and not ids(pets["titles"], pets["q"]),
            "Проверьте недостижимую пару из У03")
    require(not ids(nxt["titles"], nxt["q"]) and ids(nxt["titles"], "Ли") == nxt["target"],
            "Проверьте регистр и id для У05")
    examples = data["examples"]
    require(len(examples) >= 13, "Не хватает контрольных ответов")
    for name, raw, expected, useful in examples:
        actual, found, ok = evaluate(titles, data["tasks"][name]["target"], raw)
        require((actual, ok) == (expected, useful), f"{name}: {raw} -> {actual}, {found}")
    records = read(HERE / "observations.json")
    require([valid_trace(row, titles) for row in records] == [True, True, False],
            "Проверьте исходную выдачу, явный выбор и последовательность GET")
    print(f"Разбор без сети. {len(examples)} ответов проверены. "
          "GET без выбора обнаружен в записи 3. Для [2, 3] одной подстроки нет.", flush=True)


def prepare(folder, source, example):
    require(not folder.exists(), f"{folder} уже существует. Продолжайте в этой копии.")
    app = NOTES / "app"
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        stage = Path(tmp) / "copy"
        if source == "B":
            # Вложенная рабочая папка не должна восприниматься git apply как часть родительского Git.
            env = dict(os.environ, TMPDIR=tmp, TMP=tmp, TEMP=tmp, GIT_CEILING_DIRECTORIES=tmp)
            out = subprocess.run([sys.executable, "-B", "reference/restore.py", "B"],
                                 cwd=app, env=env, timeout=60, check=True,
                                 capture_output=True, text=True)
            stage = Path(out.stdout.strip()).resolve()
            require(stage.parent == Path(tmp).resolve(), "Проверьте путь восстановления B")
        else:
            for name in ("pom.xml", "mvnw", "mvnw.cmd", ".mvn", "src"):
                src = app / name
                require(not src.is_symlink(), f"Обнаружена ссылка {src}")
                stage.mkdir(exist_ok=True)
                if src.is_dir():
                    shutil.copytree(src, stage / name, symlinks=True)
                else:
                    shutil.copy2(src, stage / name)
            require(not any(p.is_symlink() for p in stage.rglob("*")), "В исходниках есть ссылки")
        for path in (HERE / "java").glob("*.java"):
            kind = "test" if path.name.endswith("Test.java") else "main"
            dest = stage / "src" / kind / "java" / "notes" / path.name
            require(not dest.exists(), f"В копии уже есть {path.name}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if example and path.name == "HintRule.java":
                path = HERE / "example" / path.name
            shutil.copyfile(path, dest)
        stage.rename(folder)
    print("Копия", folder, "\nПравила", folder / "src/main/java/notes/HintRule.java")


def review(events, data, task, args):
    sys.path.insert(0, str(NOTES))
    from harness import Hooks, run

    def audit(result):
        rows = json.loads(result["answer"])
        return (result["spec_rev"] == "B1" and len(rows) == 3
                and all(valid_trace(r, data["titles"]) for r in rows[:2])
                and rows[0]["reason"] == "offer" and rows[0]["choice"] is None
                and rows[0]["modelPosts"] == 1 and rows[1]["modelPosts"] == 0
                and rows[1]["reason"] == "hit" and rows[1]["choice"] == rows[0]["suggestion"]
                and rows[1]["after"]["ids"] == [1, 2]
                and valid_trace(rows[2], task["titles"])
                and rows[2]["q"] == task["q"] and rows[2]["choice"] == args.choose
                and rows[2]["modelPosts"] == (None if args.live else 1))

    result = run("B", hooks=Hooks(model=lambda _: json.dumps(events), review=audit),
                 task_id="B-u04-hints", work=WORK)
    print("Harness", result["status"], result["reason"], result["log"])
    require(result["status"] == "ok", "Отклонена последовательность действий")
    summary = {k: result[k] for k in ("feature_trace_id", "spec_rev", "task_id", "run_id", "trace_id")}
    summary.update(observations=events, case=args.case, example=args.example,
                   profile=args.model if args.live else "replay")
    trace = WORK / (result["run_id"] + ".json")
    trace.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Наблюдения", trace)


def java(folder, args, data, task, raw):
    require((folder / "mvnw").is_file(), "Сначала создайте копию через --prepare app или --prepare B")
    cfg = dict(titles=data["titles"], body=data["body"], q=task["q"], answer=raw,
               choice=args.choose, model=args.model,
               prompt=(HERE / "prompt.txt").read_text(encoding="utf-8").strip())
    if "bodies" in task:
        cfg["replacement"] = [dict(title=t, body=b) for t, b in zip(task["titles"], task["bodies"])]
    require(not (folder / "u04-input.json").is_symlink() and not (folder / "target").is_symlink(),
            "Проверьте папку результатов в копии")
    (folder / "u04-input.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    report = folder / "target" / "u04.json"
    report.unlink(missing_ok=True)
    wrapper = "mvnw.cmd" if os.name == "nt" else "mvnw"
    mode = "live" if args.live else "replay"
    subprocess.run([str(folder / wrapper), "-o", "-q", "-Du04.mode=" + mode, "test"],
                   cwd=folder, check=True, timeout=180)
    events = read(report)
    review(events, data, task, args)
    observed = events[-1]
    print(json.dumps(observed, ensure_ascii=False))
    if args.live:
        require(observed["reason"] in ("none", "offer", "unmatched", "invalid"),
                "Нет полного ответа модели. Проверьте Ollama и причину в записи.")
    else:
        expected = evaluate(task["titles"], task["target"], raw)[0]
        require(observed["reason"] == expected, f"Ожидалось решение {expected}")
        if expected == "offer":
            require(observed["suggestion"] == json.loads(raw)["suggestion"], "Изменена подсказка")
    return observed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--prepare", choices=["app", "B"], help="отдельная копия")
    modes.add_argument("--java", action="store_true", help="Spring Boot и локальный HTTP-ответ")
    modes.add_argument("--live", action="store_true", help="Spring Boot и локальная Ollama")
    modes.add_argument("--u03", choices=["base", "prompt", "lora"], help="запись из У03")
    parser.add_argument("--example", action="store_true", help="отдельный решённый вариант")
    parser.add_argument("--case", choices=["pair", "single", "impossible", "absent", "pets", "next"],
                        help="Для записи конкретного случая задайте --answer, для генерации --live")
    parser.add_argument("--answer", help="текст ответа для самостоятельной проверки")
    parser.add_argument("--choose", help="явно выбрать показанную подсказку при повторе записи")
    parser.set_defaults(model="qwen3.5:4b")
    args = parser.parse_args()
    if args.case and (args.prepare or args.u03):
        parser.error("--case относится к проверке ответа, подготовку и разбор У03 выполняйте отдельно")
    if args.case and args.answer is None and not args.live and not (args.java and args.case == "pair"):
        parser.error(f"Для --case {args.case} укажите --answer с JSON либо выберите --live. "
                     "Для пробы с подтверждением в У05 нужны --java --case next --answer и явный --choose.")
    args.case = args.case or "pair"
    require(not args.live or (args.answer is None and args.choose is None),
            "Сначала получите живой ответ, затем выберите подсказку через --java --answer и --choose")
    require(args.choose is None or (args.java and args.answer is not None),
            "Выбор доступен с --java --answer")
    data = read(HERE / "cases.json")
    controls(data)
    if args.u03:
        cases = read(HERE.parent / "u03" / "replay.json")
        entry = next((e for e in cases if e["family"] == "animal"), None)
        require(entry is not None, "Нужна запись animal У03")
        print(entry["request"], entry["titles"], entry["want"], entry[args.u03])
        require(not possible(entry["titles"], entry["want"]), "Целевая пара стала достижимой")
        reason, found, useful = evaluate(entry["titles"], entry["want"], entry[args.u03])
        print(reason, "id", found, "полезно", useful)
        return
    if args.answer is None and not (args.prepare or args.live or args.java):
        return
    tasks = {**data["tasks"], **data["transfers"]}
    task = {"titles": data["titles"], **tasks[args.case]}
    raw = args.answer if args.answer is not None else data["examples"][0][1]
    if args.prepare or args.java or args.live:
        folder = WORK / ("example" if args.example else "local")
        require(not any(p.is_symlink() for p in (WORK.parent, WORK, folder)),
                "Нужна рабочая папка без символических ссылок")
        WORK.mkdir(parents=True, exist_ok=True)
        if args.prepare:
            prepare(folder, args.prepare, args.example)
            return
        obs = java(folder, args, data, task, raw)
        if args.live:
            if obs["reason"] not in ("offer", "none"):
                raise ValueError("Клиент сохранил GET, но полезной подсказки нет")
            raw = json.dumps({"suggestion": obs["suggestion"]}, ensure_ascii=False)
    reason, found, useful = evaluate(task["titles"], task["target"], raw)
    print(args.case, reason, "расчёт B1", found, "цель", task["target"], "полезно", useful)
    require(useful, "Контроль полезности не пройден")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, TypeError, IndexError, OSError, ValueError, subprocess.SubprocessError) as error:
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            print(error.stderr, file=sys.stderr)
        sys.exit(f"У04. {error}")
